import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from .models import (
    Case,
    CaseCodeSequence,
    CaseFact,
    CaseVersion,
    DiagnosisRule,
    DisclosureMode,
    PatientFollowUpMode,
    PatientFollowUpTemplate,
    PatientProfile,
    PatientPromptMode,
    PatientPromptTemplate,
    PhysicalExam,
    PhysicalExamAsset,
    ScoringItem,
    TestDefinition,
    VersionStatus,
)
from .prompts import (
    DEFAULT_PATIENT_FOLLOW_UP_CLOSING,
    DEFAULT_PATIENT_FOLLOW_UP_QUESTIONS,
    DEFAULT_PATIENT_STYLE,
    PATIENT_FOLLOW_UP_TEMPLATE_ID,
    PATIENT_FOLLOW_UP_TEMPLATE_NAME,
    PATIENT_PROMPT_TEMPLATE_ID,
    PATIENT_STYLE_TEMPLATE_NAME,
)


class DraftConflictError(Exception):
    pass


class PublishValidationError(Exception):
    pass


@dataclass(frozen=True)
class PublishResult:
    version: CaseVersion
    created: bool


def get_patient_prompt_template() -> PatientPromptTemplate:
    template, _ = PatientPromptTemplate.objects.get_or_create(
        pk=PATIENT_PROMPT_TEMPLATE_ID,
        defaults={
            "name": PATIENT_STYLE_TEMPLATE_NAME,
            "content": DEFAULT_PATIENT_STYLE,
        },
    )
    return template


def default_patient_style() -> str:
    template = PatientPromptTemplate.objects.filter(pk=PATIENT_PROMPT_TEMPLATE_ID).first()
    if template and template.content.strip():
        return template.content.strip()
    return DEFAULT_PATIENT_STYLE


def effective_patient_style(version: CaseVersion) -> str:
    configured = version.patient_prompt.strip()
    if version.patient_prompt_mode == PatientPromptMode.CUSTOM:
        return configured or DEFAULT_PATIENT_STYLE
    if version.status == VersionStatus.PUBLISHED and configured:
        return configured
    return default_patient_style()


def get_patient_follow_up_template() -> PatientFollowUpTemplate:
    template, _ = PatientFollowUpTemplate.objects.get_or_create(
        pk=PATIENT_FOLLOW_UP_TEMPLATE_ID,
        defaults={
            "name": PATIENT_FOLLOW_UP_TEMPLATE_NAME,
            "questions": list(DEFAULT_PATIENT_FOLLOW_UP_QUESTIONS),
            "closing_text": DEFAULT_PATIENT_FOLLOW_UP_CLOSING,
        },
    )
    return template


def default_patient_follow_up() -> tuple[list[str], str]:
    template = PatientFollowUpTemplate.objects.filter(
        pk=PATIENT_FOLLOW_UP_TEMPLATE_ID
    ).first()
    if template and template.questions and template.closing_text.strip():
        return list(template.questions), template.closing_text.strip()
    return list(DEFAULT_PATIENT_FOLLOW_UP_QUESTIONS), DEFAULT_PATIENT_FOLLOW_UP_CLOSING


def effective_patient_follow_up(version: CaseVersion) -> tuple[list[str], str]:
    if version.patient_follow_up_mode == PatientFollowUpMode.DISABLED:
        return [], ""
    configured_questions = list(version.patient_follow_up_questions or [])
    configured_closing = version.patient_follow_up_closing_text.strip()
    if version.patient_follow_up_mode == PatientFollowUpMode.CUSTOM:
        if configured_questions and configured_closing:
            return configured_questions, configured_closing
        return default_patient_follow_up()
    if version.status == VersionStatus.PUBLISHED and configured_questions and configured_closing:
        return configured_questions, configured_closing
    return default_patient_follow_up()


def create_case_with_draft(*, title_internal: str, user) -> Case:
    with transaction.atomic():
        sequence = CaseCodeSequence.objects.select_for_update().get(pk=1)
        sequence.last_value += 1
        sequence.save(update_fields=["last_value"])
        case = Case.objects.create(
            code=f"CASE-{sequence.last_value:06d}",
            created_by=user,
        )
        draft = CaseVersion.objects.create(
            case=case,
            status=VersionStatus.DRAFT,
            title_internal=title_internal,
            created_by=user,
        )
        PatientProfile.objects.create(version=draft)
        PhysicalExam.objects.create(version=draft)
        return case


def patient_notes(version: CaseVersion) -> str:
    if version.patient_notes is not None:
        return version.patient_notes
    return "\n\n".join(
        fact.patient_expression
        for fact in version.facts.all()
        if fact.disclosure_mode != DisclosureMode.NEVER
    )


def update_draft(*, draft: CaseVersion, data: dict) -> CaseVersion:
    expected_updated_at: datetime | None = data.pop("expected_updated_at", None)
    nested = {
        name: data.pop(name)
        for name in (
            "patient_profile",
            "physical_exam",
            "facts",
            "tests",
            "diagnosis_rules",
            "scoring_items",
        )
        if name in data
    }

    with transaction.atomic():
        locked = CaseVersion.objects.select_for_update().get(pk=draft.pk)
        if expected_updated_at and locked.updated_at != expected_updated_at:
            raise DraftConflictError("病例草稿已被其他操作更新，请刷新后重试。")

        for field, value in data.items():
            setattr(locked, field, value)

        if "patient_profile" in nested:
            profile, _ = PatientProfile.objects.get_or_create(version=locked)
            for field, value in nested["patient_profile"].items():
                setattr(profile, field, value)
            profile.save()

        if "physical_exam" in nested:
            physical_exam, _ = PhysicalExam.objects.get_or_create(version=locked)
            for field, value in nested["physical_exam"].items():
                setattr(physical_exam, field, value)
            physical_exam.save()

        replacement_models = {
            "facts": (CaseFact, locked.facts),
            "tests": (TestDefinition, locked.tests),
            "diagnosis_rules": (DiagnosisRule, locked.diagnosis_rules),
            "scoring_items": (ScoringItem, locked.scoring_items),
        }
        for name, (model, manager) in replacement_models.items():
            if name not in nested:
                continue
            manager.all().delete()
            for item in nested[name]:
                item.pop("id", None)
                if name == "facts":
                    item["patient_expression"] = item["standard_fact"]
                model.objects.create(version=locked, **item)

        locked.save()
        return locked


def _json_value(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def draft_content(draft: CaseVersion) -> dict:
    scalar_fields = [
        "title_internal",
        "difficulty",
        "is_exam_mode",
        "time_limit_minutes",
        "enabled_stages",
        "patient_prompt_mode",
        "patient_follow_up_mode",
    ]
    profile_fields = [
        "display_name",
        "age",
        "sex",
        "occupation",
        "education",
        "personality",
        "emotion",
        "cooperation",
        "medical_literacy",
        "opening_statement",
        "avatar_asset_id",
        "voice_id",
    ]
    child_fields = {
        "facts": [
            field.name for field in CaseFact._meta.fields if field.name not in {"id", "version"}
        ],
        "tests": [
            field.name
            for field in TestDefinition._meta.fields
            if field.name not in {"id", "version"}
        ],
        "diagnosis_rules": [
            field.name
            for field in DiagnosisRule._meta.fields
            if field.name not in {"id", "version"}
        ],
        "scoring_items": [
            field.name for field in ScoringItem._meta.fields if field.name not in {"id", "version"}
        ],
    }
    profile = draft.patient_profile
    content = {field: _json_value(getattr(draft, field)) for field in scalar_fields}
    content["patient_prompt"] = effective_patient_style(draft)
    if draft.patient_notes is not None:
        content["patient_notes"] = draft.patient_notes
    follow_up_questions, follow_up_closing = effective_patient_follow_up(draft)
    content["patient_follow_up_questions"] = follow_up_questions
    content["patient_follow_up_closing_text"] = follow_up_closing
    content["patient_profile"] = {
        field: _json_value(getattr(profile, field)) for field in profile_fields
    }
    physical_exam, _ = PhysicalExam.objects.get_or_create(version=draft)
    content["physical_exam"] = {
        "findings_text": physical_exam.findings_text,
        "consent_text": physical_exam.consent_text,
        "assets": [
            {
                "kind": link.kind,
                "display_order": link.display_order,
                "sha256": link.stored_asset.sha256,
                "size_bytes": link.stored_asset.size_bytes,
                "original_name": link.stored_asset.original_name,
            }
            for link in physical_exam.assets.select_related("stored_asset").all()
        ],
    }
    for related_name, fields in child_fields.items():
        content[related_name] = [
            {field: _json_value(getattr(item, field)) for field in fields}
            for item in getattr(draft, related_name).all()
        ]
    return content


def _content_hash(content: dict) -> str:
    encoded = json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def publish_draft(*, draft: CaseVersion, user) -> PublishResult:
    with transaction.atomic():
        locked = (
            CaseVersion.objects.select_for_update()
            .select_related("case", "patient_profile")
            .get(pk=draft.pk, status=VersionStatus.DRAFT)
        )
        if not locked.patient_profile.opening_statement.strip():
            raise PublishValidationError("发布前必须填写患者开场白。")
        if not patient_notes(locked).strip():
            raise PublishValidationError("发布前必须填写患者病情资料。")
        physical_exam, _ = PhysicalExam.objects.get_or_create(version=locked)
        if not physical_exam.findings_text.strip():
            raise PublishValidationError("发布前必须填写口腔体格检查所见。")
        if physical_exam.assets.filter(
            stored_asset__deidentified_confirmed=False
        ).exists():
            raise PublishValidationError("发布前必须确认全部体格检查媒体资料已获授权并脱敏。")

        content = draft_content(locked)
        digest = _content_hash(content)
        patient_prompt = effective_patient_style(locked)
        patient_follow_up_questions, patient_follow_up_closing = (
            effective_patient_follow_up(locked)
        )
        latest = (
            CaseVersion.objects.filter(case=locked.case, status=VersionStatus.PUBLISHED)
            .order_by("-version_number")
            .first()
        )
        if latest and latest.content_hash == digest:
            return PublishResult(version=latest, created=False)

        max_version = CaseVersion.objects.filter(case=locked.case).aggregate(
            maximum=Max("version_number")
        )["maximum"]
        published = CaseVersion.objects.create(
            case=locked.case,
            status=VersionStatus.PUBLISHED,
            version_number=(max_version or 0) + 1,
            title_internal=locked.title_internal,
            difficulty=locked.difficulty,
            is_exam_mode=locked.is_exam_mode,
            time_limit_minutes=locked.time_limit_minutes,
            enabled_stages=locked.enabled_stages,
            patient_prompt_mode=locked.patient_prompt_mode,
            patient_prompt=patient_prompt,
            patient_notes=locked.patient_notes,
            patient_follow_up_mode=locked.patient_follow_up_mode,
            patient_follow_up_questions=patient_follow_up_questions,
            patient_follow_up_closing_text=patient_follow_up_closing,
            based_on=latest,
            created_by=user,
            published_at=timezone.now(),
            content_hash=digest,
        )

        profile_values = {
            field.name: getattr(locked.patient_profile, field.name)
            for field in PatientProfile._meta.fields
            if field.name not in {"id", "version"}
        }
        PatientProfile.objects.bulk_create([PatientProfile(version=published, **profile_values)])
        published_physical_exam = PhysicalExam(
            version=published,
            findings_text=physical_exam.findings_text,
            consent_text=physical_exam.consent_text,
        )
        PhysicalExam.objects.bulk_create([published_physical_exam])
        if published_physical_exam.pk is None:
            published_physical_exam = PhysicalExam.objects.get(version=published)
        PhysicalExamAsset.objects.bulk_create(
            [
                PhysicalExamAsset(
                    version=published,
                    physical_exam=published_physical_exam,
                    stored_asset=link.stored_asset,
                    kind=link.kind,
                    display_order=link.display_order,
                )
                for link in physical_exam.assets.select_related("stored_asset").all()
            ]
        )

        for model, related_name in (
            (CaseFact, "facts"),
            (TestDefinition, "tests"),
            (DiagnosisRule, "diagnosis_rules"),
            (ScoringItem, "scoring_items"),
        ):
            field_names = [
                field.name for field in model._meta.fields if field.name not in {"id", "version"}
            ]
            copies = [
                model(
                    version=published,
                    **{field: getattr(item, field) for field in field_names},
                )
                for item in getattr(locked, related_name).all()
            ]
            model.objects.bulk_create(copies)

        return PublishResult(version=published, created=True)
