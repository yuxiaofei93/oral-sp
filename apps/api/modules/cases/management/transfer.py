import base64
import hashlib
import json
import os
import re
from pathlib import Path

from django.core import serializers
from django.db import connection, transaction

from ..assets import asset_path
from ..models import (
    Case,
    CaseCodeSequence,
    CaseVersion,
    DiagnosisRule,
    PatientProfile,
    PhysicalExam,
    PhysicalExamAsset,
    ScoringItem,
    StoredAsset,
    TestDefinition,
)

MODELS = (
    Case,
    CaseVersion,
    PatientProfile,
    PhysicalExam,
    StoredAsset,
    PhysicalExamAsset,
    TestDefinition,
    DiagnosisRule,
    ScoringItem,
)
MODEL_LABELS = {model._meta.label_lower for model in MODELS}
FORMAT = "oral-sp-cases-v1"


def verify_asset(asset, content):
    if len(content) != asset.size_bytes or hashlib.sha256(content).hexdigest() != asset.sha256:
        raise ValueError(f"附件校验失败：{asset.object_key}")


@transaction.atomic
def export_cases(codes):
    cases = Case.objects.all()
    if codes:
        cases = cases.filter(code__in=codes)
    cases = list(cases)
    missing = set(codes) - {case.code for case in cases}
    if missing:
        raise ValueError(f"病例不存在：{', '.join(sorted(missing))}")
    versions = CaseVersion.objects.filter(case__in=cases)
    links = PhysicalExamAsset.objects.filter(version__in=versions)
    assets = list(StoredAsset.objects.filter(physical_exam_links__in=links).distinct())
    records = [
        *cases,
        *versions,
        *PatientProfile.objects.filter(version__in=versions),
        *PhysicalExam.objects.filter(version__in=versions),
        *assets,
        *links,
        *TestDefinition.objects.filter(version__in=versions),
        *DiagnosisRule.objects.filter(version__in=versions),
        *ScoringItem.objects.filter(version__in=versions),
    ]
    attachments = {}
    for asset in assets:
        content = asset_path(asset).read_bytes()
        verify_asset(asset, content)
        attachments[str(asset.pk)] = base64.b64encode(content).decode("ascii")
    return {
        "format": FORMAT,
        "records": json.loads(serializers.serialize("json", records)),
        "attachments": attachments,
    }, len(cases)


def write_archive(path, archive):
    with open(path, "x", encoding="utf-8", opener=private_open) as output:
        try:
            json.dump(archive, output, ensure_ascii=False)
            output.flush()
        except Exception:
            path.unlink(missing_ok=True)
            raise


def import_cases(path: Path, owner):
    archive = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(archive, dict) or archive.get("format") != FORMAT:
        raise ValueError("无法识别病例包格式。")
    records = archive["records"]
    attachments = archive["attachments"]
    if not isinstance(records, list) or not isinstance(attachments, dict):
        raise ValueError("病例包结构无效。")
    for record in records:
        if record["model"] not in MODEL_LABELS or record.get("pk") is None:
            raise ValueError("病例包包含无效记录。")
        if record["model"] in {"cases.case", "cases.caseversion", "cases.storedasset"}:
            record["fields"]["created_by"] = owner.pk
    objects = [entry.object for entry in serializers.deserialize("python", records)]
    case_objects = [obj for obj in objects if isinstance(obj, Case)]
    assets = [obj for obj in objects if isinstance(obj, StoredAsset)]
    if set(attachments) != {str(asset.pk) for asset in assets}:
        raise ValueError("病例包的附件清单与记录不一致。")
    # All relationships other than the explicitly selected account must be portable.
    keys = {(type(obj), obj.pk) for obj in objects}
    if len(keys) != len(objects):
        raise ValueError("病例包包含重复记录。")
    for obj in objects:
        for field in obj._meta.concrete_fields:
            if field.is_relation and field.name != "created_by":
                value = getattr(obj, field.attname)
                if value is not None and (field.related_model, value) not in keys:
                    raise ValueError(f"病例包缺少关联记录：{obj._meta.label}.{field.name}")
    created_files = []
    try:
        with transaction.atomic():
            sequence = CaseCodeSequence.objects.select_for_update().get(pk=1)
            codes = [case.code for case in case_objects]
            if Case.objects.filter(code__in=codes).exists():
                raise ValueError("目标数据库已有同编号病例。")
            for obj in objects:
                # Preserve published versions and timestamps while requiring new rows.
                obj.save_base(raw=True, force_insert=True)
            connection.check_constraints(
                table_names=[model._meta.db_table for model in MODELS]
            )
            for code in codes:
                if match := re.fullmatch(r"CASE-([0-9]+)", code):
                    sequence.last_value = max(sequence.last_value, int(match[1]))
            sequence.save(update_fields=["last_value"])
            for asset in assets:
                content = base64.b64decode(attachments[str(asset.pk)], validate=True)
                verify_asset(asset, content)
                destination = asset_path(asset)
                destination.parent.mkdir(parents=True, exist_ok=True)
                try:
                    with open(destination, "xb", opener=private_open) as output:
                        created_files.append(destination)
                        output.write(content)
                except FileExistsError:
                    verify_asset(asset, destination.read_bytes())
    except Exception:
        for destination in created_files:
            destination.unlink(missing_ok=True)
        raise
    return len(case_objects)


def private_open(path, flags):
    return os.open(path, flags, 0o600)
