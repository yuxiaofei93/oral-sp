import os
from dataclasses import dataclass
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from modules.accounts.models import RoleCode
from modules.cases.models import DisclosureMode, PhysicalExam, VersionStatus
from modules.cases.prompts import (
    INTERVIEW_END_CLARIFICATION_QUESTION,
    INTERVIEW_END_CONFIRMATION_QUESTION,
    INTERVIEW_END_CONFIRMED_RESPONSE,
    INTERVIEW_END_CONTINUE_RESPONSE,
)
from modules.cases.services import effective_patient_follow_up, effective_patient_style

from .gateways import (
    FOLLOW_UP_ASK_ACTION,
    FOLLOW_UP_CLOSE_ACTION,
    INTERVIEW_END_AMBIGUOUS_ACTION,
    INTERVIEW_END_CONFIRM_ACTION,
    INTERVIEW_END_CONTINUE_ACTION,
    INTERVIEW_END_PROMPT_VERSION,
    PAIN_QUALITY_QUESTION,
    PATIENT_ANSWER_PROMPT_VERSION,
    PATIENT_FOLLOW_UP_PROMPT_VERSION,
    PATIENT_ROUTE_PROMPT_VERSION,
    PHYSICAL_EXAM_INTENT,
    RULE_BASED_ANSWER_PROMPT_VERSION,
    STUDENT_TURN_ANSWER_PATIENT,
    FollowUpResult,
    GatewayError,
    GatewayResult,
    InterviewEndResult,
    PatientFact,
    PatientGateway,
    RoutingResult,
    answer_repeats_written_fact,
    covered_follow_up_question_indices,
    follow_up_request_hash,
    get_patient_gateway,
    interview_end_request_hash,
    request_hash,
    spoken_patient_fallback,
    student_turn_asks_patient,
)
from .models import (
    AssignmentStatus,
    AssignmentStudent,
    CaseAssignment,
    InterviewEndEvent,
    InterviewStatus,
    Message,
    MessageKind,
    MessageRole,
    ModelCall,
    ModelCallStatus,
    PatientFollowUpProgress,
    PatientFollowUpStatus,
    PhysicalExamRelease,
    ResponseStatus,
    SessionStage,
    SessionStageEvent,
    SessionStatus,
    SimulationSession,
    StageSubmission,
    SubmissionType,
)
from .reviews import (
    effective_decision,
    effective_score,
    latest_review,
    review_overrides,
    score_summary,
    unresolved_issues,
)
from .scoring import generate_assessment

RETENTION_DAYS = 180


class SimulationError(Exception):
    code = "simulation_error"


class AssignmentUnavailableError(SimulationError):
    code = "assignment_unavailable"


class AttemptAlreadyUsedError(SimulationError):
    code = "attempt_already_used"


class SessionExpiredError(SimulationError):
    code = "session_expired"


class SessionLockedError(SimulationError):
    code = "session_locked"


class CaseDraftConflictError(SimulationError):
    code = "case_draft_conflict"


class ModelUnavailableError(SimulationError):
    code = "model_unavailable"


class FeedbackUnavailableError(SimulationError):
    code = "feedback_unavailable"


@dataclass(frozen=True)
class StartSessionResult:
    session: SimulationSession
    created: bool


@dataclass(frozen=True)
class ExchangeResult:
    student_message: Message
    patient_message: Message | None
    reused: bool
    interaction_type: str


@dataclass(frozen=True)
class FollowUpDecisionOutcome:
    result: FollowUpResult
    request_hash: str
    call_status: str
    call_error: str = ""


@dataclass(frozen=True)
class InterviewEndDecisionOutcome:
    result: InterviewEndResult
    request_hash: str
    call_status: str
    call_error: str = ""


@dataclass(frozen=True)
class RequestInterviewEndResult:
    patient_message: Message
    reused: bool


def create_assignment(
    *,
    title: str,
    case_version,
    class_group,
    duration_minutes: int,
    opens_at,
    deadline_at,
    user,
) -> CaseAssignment:
    if case_version.status != VersionStatus.PUBLISHED:
        raise AssignmentUnavailableError("只能发布已经生成版本号的病例。")
    try:
        physical_exam_findings = case_version.physical_exam.findings_text
    except PhysicalExam.DoesNotExist:
        physical_exam_findings = ""
    if not physical_exam_findings.strip():
        raise AssignmentUnavailableError("该病例版本缺少口腔体格检查资料，不能发布任务。")
    if not case_version.case.is_active:
        raise AssignmentUnavailableError("该病例已经停用，不能发布新任务。")
    latest_version_id = (
        case_version.case.versions.filter(status=VersionStatus.PUBLISHED)
        .order_by("-version_number")
        .values_list("id", flat=True)
        .first()
    )
    if case_version.id != latest_version_id:
        raise AssignmentUnavailableError("只能使用该病例的最新发布版本创建任务。")
    if not class_group.is_active:
        raise AssignmentUnavailableError("该班级已经停用，不能发布新任务。")
    can_use_case = case_version.case.created_by_id == user.id
    can_manage_class = class_group.created_by_id == user.id
    elevated = user.is_superuser or user.has_role(RoleCode.ADMINISTRATOR)
    if not elevated and not can_use_case:
        raise AssignmentUnavailableError("你没有该病例的任务发布权限。")
    if not (elevated or can_manage_class):
        raise AssignmentUnavailableError("你没有该班级的任务发布权限。")

    students = list(class_group.memberships.values_list("student_id", flat=True))
    if not students:
        raise AssignmentUnavailableError("班级中没有学生，无法发布任务。")

    with transaction.atomic():
        assignment = CaseAssignment(
            title=title,
            case_version=case_version,
            class_group=class_group,
            duration_minutes=duration_minutes,
            opens_at=opens_at,
            deadline_at=deadline_at,
            created_by=user,
        )
        assignment.full_clean()
        assignment.save()
        AssignmentStudent.objects.bulk_create(
            [
                AssignmentStudent(assignment=assignment, student_id=student_id)
                for student_id in students
            ]
        )
        return assignment


def close_assignment(*, assignment: CaseAssignment) -> CaseAssignment:
    now = timezone.now()
    with transaction.atomic():
        locked = CaseAssignment.objects.select_for_update().get(pk=assignment.pk)
        if locked.status != AssignmentStatus.CLOSED:
            locked.status = AssignmentStatus.CLOSED
            locked.save(update_fields=["status", "updated_at"])
            SimulationSession.objects.filter(
                assignment=locked,
                status=SessionStatus.ACTIVE,
            ).update(
                status=SessionStatus.EXPIRED,
                completed_at=now,
                retention_expires_at=now + timedelta(days=RETENTION_DAYS),
                updated_at=now,
            )
            Message.objects.filter(
                session__assignment=locked,
                role=MessageRole.STUDENT,
                response_status=ResponseStatus.PROCESSING,
            ).update(
                response_status=ResponseStatus.FAILED,
                error_code="assignment_closed",
            )
    for session in SimulationSession.objects.filter(assignment=locked):
        generate_assessment(session)
    return locked


def release_feedback(*, assignment: CaseAssignment) -> CaseAssignment:
    current = CaseAssignment.objects.get(pk=assignment.pk)
    if current.status != AssignmentStatus.CLOSED:
        raise FeedbackUnavailableError("必须先结束任务，才能统一发布反馈。")
    for session in SimulationSession.objects.filter(assignment=current):
        generate_assessment(session)
    with transaction.atomic():
        locked = CaseAssignment.objects.select_for_update().get(pk=assignment.pk)
        if locked.status != AssignmentStatus.CLOSED:
            raise FeedbackUnavailableError("必须先结束任务，才能统一发布反馈。")
        if locked.feedback_released_at is None:
            locked.feedback_released_at = timezone.now()
            locked.save(update_fields=["feedback_released_at", "updated_at"])
        return locked


def _expire_if_needed(session: SimulationSession, *, now=None) -> bool:
    now = now or timezone.now()
    if session.status == SessionStatus.ACTIVE and (
        now >= session.deadline_at or session.assignment.status == AssignmentStatus.CLOSED
    ):
        session.status = SessionStatus.EXPIRED
        session.completed_at = now
        session.retention_expires_at = now + timedelta(days=RETENTION_DAYS)
        session.save(
            update_fields=[
                "status",
                "completed_at",
                "retention_expires_at",
                "updated_at",
            ]
        )
        generate_assessment(session)
        return True
    return session.status == SessionStatus.EXPIRED


def expire_overdue_sessions(*, now=None) -> int:
    now = now or timezone.now()
    session_ids = list(
        SimulationSession.objects.filter(status=SessionStatus.ACTIVE)
        .filter(Q(deadline_at__lte=now) | Q(assignment__status=AssignmentStatus.CLOSED))
        .values_list("id", flat=True)
    )
    expired_count = 0
    for session_id in session_ids:
        with transaction.atomic():
            session = (
                SimulationSession.objects.select_for_update()
                .select_related("assignment")
                .get(pk=session_id)
            )
            was_active = session.status == SessionStatus.ACTIVE
            if _expire_if_needed(session, now=now) and was_active:
                expired_count += 1
    return expired_count


def start_session(*, assignment: CaseAssignment, student) -> StartSessionResult:
    now = timezone.now()
    with transaction.atomic():
        locked_assignment = CaseAssignment.objects.select_for_update().get(pk=assignment.pk)
        if not AssignmentStudent.objects.filter(
            assignment=locked_assignment,
            student=student,
        ).exists():
            raise AssignmentUnavailableError("你不在该任务名单中。")
        if (
            locked_assignment.status != AssignmentStatus.OPEN
            or now < locked_assignment.opens_at
            or now >= locked_assignment.deadline_at
        ):
            raise AssignmentUnavailableError("该问诊任务当前不可进入。")

        existing = SimulationSession.objects.filter(
            assignment=locked_assignment,
            student=student,
        ).first()
        if existing:
            if not _expire_if_needed(existing, now=now) and existing.status == SessionStatus.ACTIVE:
                return StartSessionResult(session=existing, created=False)
            raise AttemptAlreadyUsedError("该病例任务只允许一次作答。")

        deadline = min(
            locked_assignment.deadline_at,
            now + timedelta(minutes=locked_assignment.duration_minutes),
        )
        try:
            session = SimulationSession.objects.create(
                assignment=locked_assignment,
                student=student,
                case_version=locked_assignment.case_version,
                started_at=now,
                deadline_at=deadline,
                retention_expires_at=deadline + timedelta(days=RETENTION_DAYS),
            )
        except IntegrityError as error:
            raise AttemptAlreadyUsedError("该病例任务只允许一次作答。") from error
        SessionStageEvent.objects.create(
            session=session,
            from_stage="",
            to_stage=SessionStage.INTERVIEW,
        )
        return StartSessionResult(session=session, created=True)


def require_active_session(*, session: SimulationSession, student) -> SimulationSession:
    if session.student_id != student.id:
        raise AssignmentUnavailableError("无权访问该问诊会话。")
    expired = False
    with transaction.atomic():
        locked = SimulationSession.objects.select_for_update().select_related("assignment").get(
            pk=session.pk
        )
        if _expire_if_needed(locked):
            expired = True
        elif locked.status != SessionStatus.ACTIVE:
            raise SessionLockedError("该问诊会话已经结束。")
    if expired:
        raise SessionExpiredError("考试时间已经结束，当前内容已自动保存。")
    return locked


def remaining_seconds(session: SimulationSession) -> int:
    if session.status != SessionStatus.ACTIVE:
        return 0
    return max(0, int((session.deadline_at - timezone.now()).total_seconds()))


def refresh_session_status(*, session: SimulationSession, student) -> SimulationSession:
    if session.student_id != student.id:
        raise AssignmentUnavailableError("无权访问该问诊会话。")
    with transaction.atomic():
        locked = SimulationSession.objects.select_for_update().select_related("assignment").get(
            pk=session.pk
        )
        _expire_if_needed(locked)
        return locked


def _patient_facts(session: SimulationSession) -> list[PatientFact]:
    return [
        PatientFact(
            code=fact.code,
            standard_fact=fact.standard_fact,
            patient_expression=fact.patient_expression,
            disclosure_mode=fact.disclosure_mode,
            certainty=fact.certainty,
        )
        for fact in session.case_version.facts.exclude(disclosure_mode=DisclosureMode.NEVER)
    ]


def _conversation_history(*, session: SimulationSession, current_message: Message) -> list[dict]:
    messages = list(
        session.messages.exclude(pk=current_message.pk)
        .exclude(role=MessageRole.SYSTEM)
        .order_by("sequence")
    )
    return [
        {"role": message.role, "content": message.content}
        for message in messages
    ]


def _diagnosis_leaked(session: SimulationSession, answer: str) -> bool:
    normalized = answer.casefold()
    for rule in session.case_version.diagnosis_rules.all():
        terms = [rule.name, *rule.aliases]
        if any(str(term).casefold() in normalized for term in terms if len(str(term).strip()) >= 2):
            return True
    return False


def _create_student_message(*, session: SimulationSession, content: str, client_message_id: str):
    with transaction.atomic():
        locked = SimulationSession.objects.select_for_update().select_related("assignment").get(
            pk=session.pk
        )
        if _expire_if_needed(locked):
            raise SessionExpiredError("考试时间已经结束，当前内容已自动保存。")
        if locked.stage != SessionStage.INTERVIEW or locked.status != SessionStatus.ACTIVE:
            raise SessionLockedError("当前会话不允许继续向患者提问。")

        existing = Message.objects.filter(
            session=locked,
            client_message_id=client_message_id,
            role=MessageRole.STUDENT,
        ).first()
        if existing:
            return existing, True
        if locked.interview_status == InterviewStatus.ENDED:
            raise SessionLockedError("问诊对话已经结束，不能继续向患者提问。")

        locked.last_message_sequence += 1
        locked.save(update_fields=["last_message_sequence", "updated_at"])
        try:
            message = Message.objects.create(
                session=locked,
                sequence=locked.last_message_sequence,
                role=MessageRole.STUDENT,
                content=content,
                client_message_id=client_message_id,
                response_status=ResponseStatus.PROCESSING,
            )
        except IntegrityError:
            message = Message.objects.get(
                session=locked,
                client_message_id=client_message_id,
                role=MessageRole.STUDENT,
            )
            return message, True
        return message, False


def _save_patient_response(
    *,
    student_message: Message,
    result: GatewayResult,
    hashed_request: str,
    call_status: str,
    call_error: str = "",
    prompt_version: str = RULE_BASED_ANSWER_PROMPT_VERSION,
) -> Message:
    with transaction.atomic():
        locked_session = SimulationSession.objects.select_for_update().get(
            pk=student_message.session_id
        )
        locked_student = Message.objects.select_for_update().get(pk=student_message.pk)
        existing = Message.objects.filter(reply_to=locked_student).first()
        if existing:
            return existing
        if (
            locked_session.status != SessionStatus.ACTIVE
            or locked_session.stage != SessionStage.INTERVIEW
        ):
            locked_student.response_status = ResponseStatus.FAILED
            locked_student.error_code = "session_ended"
            locked_student.save(update_fields=["response_status", "error_code"])
            ModelCall.objects.create(
                session=locked_session,
                student_message=locked_student,
                provider=result.provider,
                model=result.model,
                prompt_version=prompt_version,
                request_hash=hashed_request,
                matched_fact_codes=result.fact_codes,
                status=ModelCallStatus.FAILED,
                latency_ms=result.latency_ms,
                input_tokens=result.input_tokens,
                output_tokens=result.output_tokens,
                error_code="session_ended",
            )
            raise SessionExpiredError("会话已结束，本次患者回答未写入考试记录。")

        locked_session.last_message_sequence += 1
        locked_session.save(update_fields=["last_message_sequence", "updated_at"])
        patient_message = Message.objects.create(
            session=locked_session,
            sequence=locked_session.last_message_sequence,
            role=MessageRole.PATIENT,
            content=result.answer,
            reply_to=locked_student,
        )
        locked_student.response_status = ResponseStatus.COMPLETED
        locked_student.error_code = call_error
        locked_student.save(update_fields=["response_status", "error_code"])
        ModelCall.objects.create(
            session=locked_session,
            student_message=locked_student,
            patient_message=patient_message,
            provider=result.provider,
            model=result.model,
            prompt_version=prompt_version,
            request_hash=hashed_request,
            matched_fact_codes=result.fact_codes,
            status=call_status,
            latency_ms=result.latency_ms,
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            error_code=call_error,
        )
        return patient_message


def _save_routing_call(
    *,
    student_message: Message,
    result: RoutingResult | GatewayResult,
    hashed_request: str,
    status: str,
    error_code: str = "",
) -> None:
    is_combined_response = isinstance(result, GatewayResult)
    ModelCall.objects.create(
        session=student_message.session,
        student_message=student_message,
        provider=result.provider,
        model=result.model,
        prompt_version=(
            PATIENT_ANSWER_PROMPT_VERSION if is_combined_response else PATIENT_ROUTE_PROMPT_VERSION
        ),
        request_hash=hashed_request,
        matched_fact_codes=[] if is_combined_response else result.fact_codes,
        routed_intent=result.intent,
        route_confidence=result.confidence,
        status=status,
        latency_ms=result.latency_ms,
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
        error_code=error_code,
    )


def _existing_interaction_type(student_message: Message) -> str:
    release = PhysicalExamRelease.objects.filter(session=student_message.session).first()
    if release and release.trigger_message_id == student_message.id:
        return "physical_exam_released"
    reply = Message.objects.filter(reply_to=student_message).first()
    if reply and reply.kind == MessageKind.PHYSICAL_EXAM_CONSENT:
        return "physical_exam_reopened"
    if reply and reply.kind in (
        MessageKind.PATIENT_FOLLOW_UP_QUESTION,
        MessageKind.PATIENT_FOLLOW_UP_CLOSING,
    ):
        return "patient_follow_up"
    if reply and reply.kind == MessageKind.INTERVIEW_END_CLOSING:
        return "interview_end_confirmed"
    if reply and reply.kind == MessageKind.INTERVIEW_END_CONTINUE:
        return "interview_end_continued"
    if reply and reply.kind == MessageKind.INTERVIEW_END_CONFIRMATION:
        return "interview_end_clarification"
    return "patient_answer"


def _fallback_follow_up_result(
    *,
    questions: list[str],
    eligible_question_indices: list[int],
    closing_text: str,
    provider: str = "rules",
    model: str = "follow-up-queue-fallback-v1",
) -> FollowUpResult:
    if eligible_question_indices:
        question_index = eligible_question_indices[0]
        return FollowUpResult(
            action=FOLLOW_UP_ASK_ACTION,
            message=questions[question_index],
            question_index=question_index,
            provider=provider,
            model=model,
            latency_ms=1,
        )
    return FollowUpResult(
        action=FOLLOW_UP_CLOSE_ACTION,
        message=closing_text,
        question_index=None,
        provider=provider,
        model=model,
        latency_ms=1,
    )


def _decide_patient_follow_up(
    *,
    gateway: PatientGateway | None,
    history: list[dict],
    questions: list[str],
    current_question_index: int | None,
    next_question_index: int,
    closing_text: str,
    patient_style: str,
) -> FollowUpDecisionOutcome:
    covered_indices = covered_follow_up_question_indices(
        history=history,
        questions=questions,
    )
    eligible_question_indices = [
        index
        for index in range(next_question_index, len(questions))
        if index not in covered_indices
    ]
    if (
        current_question_index is not None
        and current_question_index not in covered_indices
        and current_question_index not in eligible_question_indices
    ):
        eligible_question_indices.insert(0, current_question_index)
    hashed_request = follow_up_request_hash(
        history=history,
        questions=questions,
        current_question_index=current_question_index,
        next_question_index=next_question_index,
        eligible_question_indices=eligible_question_indices,
        closing_text=closing_text,
        patient_style=patient_style,
    )
    active_gateway = gateway
    try:
        active_gateway = active_gateway or get_patient_gateway()
        result = active_gateway.follow_up(
            history=history,
            questions=questions,
            current_question_index=current_question_index,
            next_question_index=next_question_index,
            eligible_question_indices=eligible_question_indices,
            closing_text=closing_text,
            patient_style=patient_style,
        )
        valid_indices = set(eligible_question_indices)
        if not result.message.strip() or len(result.message) > 500:
            raise GatewayError(
                "患者追问控制器返回了无效内容。",
                code="invalid_follow_up_result",
            )
        if (
            result.action == FOLLOW_UP_ASK_ACTION
            and result.question_index not in valid_indices
        ):
            raise GatewayError(
                "患者追问控制器返回了未知主题。",
                code="invalid_follow_up_topic",
            )
        if result.action == FOLLOW_UP_CLOSE_ACTION and (
            result.question_index is not None
            or "？" in result.message
            or "?" in result.message
        ):
            raise GatewayError(
                "患者追问控制器返回了无效收尾。",
                code="invalid_follow_up_result",
            )
        if result.action not in (FOLLOW_UP_ASK_ACTION, FOLLOW_UP_CLOSE_ACTION):
            raise GatewayError(
                "患者追问控制器返回了未知动作。",
                code="invalid_follow_up_result",
            )
        return FollowUpDecisionOutcome(
            result=result,
            request_hash=hashed_request,
            call_status=ModelCallStatus.SUCCEEDED,
        )
    except GatewayError as error:
        client = getattr(active_gateway, "client", None)
        provider = (
            getattr(client, "provider", "")
            or os.environ.get("LLM_PROVIDER", "unavailable")
        )
        model = (
            getattr(client, "model", "")
            or os.environ.get("LLM_MODEL", "unavailable")
        )
        return FollowUpDecisionOutcome(
            result=_fallback_follow_up_result(
                questions=questions,
                eligible_question_indices=eligible_question_indices,
                closing_text=closing_text,
                provider=provider,
                model=model,
            ),
            request_hash=hashed_request,
            call_status=ModelCallStatus.FAILED,
            call_error=error.code,
        )


def _save_follow_up_call(
    *,
    student_message: Message,
    patient_message: Message,
    outcome: FollowUpDecisionOutcome,
) -> None:
    result = outcome.result
    ModelCall.objects.create(
        session=student_message.session,
        student_message=student_message,
        patient_message=patient_message,
        provider=result.provider,
        model=result.model,
        prompt_version=PATIENT_FOLLOW_UP_PROMPT_VERSION,
        request_hash=outcome.request_hash,
        matched_fact_codes=(
            [f"follow_up.{result.question_index}"]
            if result.question_index is not None
            else []
        ),
        routed_intent=result.action,
        status=outcome.call_status,
        latency_ms=result.latency_ms,
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
        error_code=outcome.call_error,
    )


def _patient_follow_up_exchange(
    *,
    session: SimulationSession,
    content: str,
    client_message_id: str,
    gateway: PatientGateway | None = None,
) -> ExchangeResult | None:
    with transaction.atomic():
        locked_session = SimulationSession.objects.select_for_update().get(
            pk=session.pk
        )
        locked_student = (
            Message.objects.select_for_update()
            .filter(
                session=locked_session,
                client_message_id=client_message_id,
                role=MessageRole.STUDENT,
            )
            .first()
        )
        if locked_student:
            existing_reply = Message.objects.filter(reply_to=locked_student).first()
            if existing_reply:
                if existing_reply.kind in (
                    MessageKind.PATIENT_FOLLOW_UP_QUESTION,
                    MessageKind.PATIENT_FOLLOW_UP_CLOSING,
                ):
                    return ExchangeResult(
                        locked_student,
                        existing_reply,
                        True,
                        "patient_follow_up",
                    )
                return None
            if locked_student.response_status != ResponseStatus.PROCESSING:
                return None
        progress = (
            PatientFollowUpProgress.objects.select_for_update()
            .filter(
                session=locked_session,
                status=PatientFollowUpStatus.AWAITING_ANSWER,
            )
            .first()
        )
        if progress is None:
            return None
        if (
            locked_session.status != SessionStatus.ACTIVE
            or locked_session.stage != SessionStage.INTERVIEW
        ):
            if locked_student:
                locked_student.response_status = ResponseStatus.FAILED
                locked_student.error_code = "session_ended"
                locked_student.save(update_fields=["response_status", "error_code"])
            raise SessionExpiredError("会话已结束，本次患者主动问答未写入考试记录。")

        reused = locked_student is not None
        if locked_student is None:
            locked_session.last_message_sequence += 1
            locked_student = Message.objects.create(
                session=locked_session,
                sequence=locked_session.last_message_sequence,
                role=MessageRole.STUDENT,
                content=content,
                client_message_id=client_message_id,
                response_status=ResponseStatus.PROCESSING,
            )

        questions, closing_text = effective_patient_follow_up(locked_session.case_version)
        next_question_index = progress.next_question_index
        current_question_index = (
            next_question_index - 1 if next_question_index > 0 else None
        )
        history = _conversation_history(
            session=locked_session,
            current_message=locked_student,
        )
        history.append({"role": MessageRole.STUDENT, "content": locked_student.content})
        outcome = _decide_patient_follow_up(
            gateway=gateway,
            history=history,
            questions=questions,
            current_question_index=current_question_index,
            next_question_index=next_question_index,
            closing_text=closing_text,
            patient_style=effective_patient_style(locked_session.case_version),
        )
        if outcome.result.action == FOLLOW_UP_ASK_ACTION:
            assert outcome.result.question_index is not None
            message_content = outcome.result.message
            kind = MessageKind.PATIENT_FOLLOW_UP_QUESTION
            progress.next_question_index = max(
                next_question_index,
                outcome.result.question_index + 1,
            )
            progress_fields = ["next_question_index"]
        else:
            message_content = outcome.result.message
            kind = MessageKind.PATIENT_FOLLOW_UP_CLOSING
            progress.status = PatientFollowUpStatus.COMPLETED
            progress.completed_at = timezone.now()
            progress_fields = ["status", "completed_at"]

        locked_session.last_message_sequence += 1
        patient_message = Message.objects.create(
            session=locked_session,
            sequence=locked_session.last_message_sequence,
            role=MessageRole.PATIENT,
            kind=kind,
            content=message_content,
            reply_to=locked_student,
        )
        locked_session.save(update_fields=["last_message_sequence", "updated_at"])
        progress.save(update_fields=progress_fields)
        locked_student.response_status = ResponseStatus.COMPLETED
        locked_student.error_code = outcome.call_error
        locked_student.save(update_fields=["response_status", "error_code"])
        _save_follow_up_call(
            student_message=locked_student,
            patient_message=patient_message,
            outcome=outcome,
        )
        return ExchangeResult(
            locked_student,
            patient_message,
            reused,
            "patient_follow_up",
        )


def _save_physical_exam_response(
    *,
    student_message: Message,
    follow_up_outcome: FollowUpDecisionOutcome | None = None,
) -> tuple[Message, str]:
    with transaction.atomic():
        locked_session = SimulationSession.objects.select_for_update().get(
            pk=student_message.session_id
        )
        locked_student = Message.objects.select_for_update().get(pk=student_message.pk)
        existing = Message.objects.filter(reply_to=locked_student).first()
        if existing:
            return existing, _existing_interaction_type(locked_student)
        if (
            locked_session.status != SessionStatus.ACTIVE
            or locked_session.stage != SessionStage.INTERVIEW
        ):
            locked_student.response_status = ResponseStatus.FAILED
            locked_student.error_code = "session_ended"
            locked_student.save(update_fields=["response_status", "error_code"])
            raise SessionExpiredError("会话已结束，本次体格检查请求未写入考试记录。")

        release = PhysicalExamRelease.objects.filter(session=locked_session).first()
        physical_exam = PhysicalExam.objects.get(version=locked_session.case_version)
        locked_session.last_message_sequence += 1
        consent_message = Message.objects.create(
            session=locked_session,
            sequence=locked_session.last_message_sequence,
            role=MessageRole.PATIENT,
            kind=MessageKind.PHYSICAL_EXAM_CONSENT,
            content=(
                "刚才已经检查过了，您可以再查看检查结果。"
                if release
                else physical_exam.consent_text
            ),
            reply_to=locked_student,
        )
        interaction_type = "physical_exam_reopened"
        if release is None:
            locked_session.last_message_sequence += 1
            result_message = Message.objects.create(
                session=locked_session,
                sequence=locked_session.last_message_sequence,
                role=MessageRole.SYSTEM,
                kind=MessageKind.PHYSICAL_EXAM_RESULT,
                content=physical_exam.findings_text,
            )
            PhysicalExamRelease.objects.create(
                session=locked_session,
                trigger_message=locked_student,
                consent_message=consent_message,
                result_message=result_message,
            )
            questions, _ = effective_patient_follow_up(locked_session.case_version)
            if questions:
                assert follow_up_outcome is not None
                outcome = follow_up_outcome
                kind = (
                    MessageKind.PATIENT_FOLLOW_UP_QUESTION
                    if outcome.result.action == FOLLOW_UP_ASK_ACTION
                    else MessageKind.PATIENT_FOLLOW_UP_CLOSING
                )
                locked_session.last_message_sequence += 1
                follow_up_message = Message.objects.create(
                    session=locked_session,
                    sequence=locked_session.last_message_sequence,
                    role=MessageRole.PATIENT,
                    kind=kind,
                    content=outcome.result.message,
                )
                progress_values = {
                    "next_question_index": (
                        (outcome.result.question_index or 0) + 1
                        if outcome.result.action == FOLLOW_UP_ASK_ACTION
                        else len(questions)
                    ),
                    "status": (
                        PatientFollowUpStatus.AWAITING_ANSWER
                        if outcome.result.action == FOLLOW_UP_ASK_ACTION
                        else PatientFollowUpStatus.COMPLETED
                    ),
                    "completed_at": (
                        None
                        if outcome.result.action == FOLLOW_UP_ASK_ACTION
                        else timezone.now()
                    ),
                }
                PatientFollowUpProgress.objects.create(
                    session=locked_session,
                    **progress_values,
                )
                _save_follow_up_call(
                    student_message=locked_student,
                    patient_message=follow_up_message,
                    outcome=outcome,
                )
            interaction_type = "physical_exam_released"
        locked_session.save(update_fields=["last_message_sequence", "updated_at"])
        locked_student.response_status = ResponseStatus.COMPLETED
        locked_student.error_code = ""
        locked_student.save(update_fields=["response_status", "error_code"])
        return consent_message, interaction_type


def request_interview_end(
    *,
    session: SimulationSession,
    student,
) -> RequestInterviewEndResult:
    if session.student_id != student.id:
        raise AssignmentUnavailableError("无权访问该问诊会话。")
    with transaction.atomic():
        locked = SimulationSession.objects.select_for_update().select_related("assignment").get(
            pk=session.pk
        )
        if _expire_if_needed(locked):
            raise SessionExpiredError("考试时间已经结束，当前内容已自动保存。")
        if locked.status != SessionStatus.ACTIVE or locked.stage != SessionStage.INTERVIEW:
            raise SessionLockedError("该问诊会话已经结束。")
        if locked.interview_status == InterviewStatus.ENDED:
            raise SessionLockedError("问诊对话已经确认结束。")
        if Message.objects.filter(
            session=locked,
            role=MessageRole.STUDENT,
            response_status=ResponseStatus.PROCESSING,
        ).exists():
            raise SessionLockedError("仍有患者回答正在生成，请等待回答完成后再结束问诊。")
        if locked.interview_status == InterviewStatus.AWAITING_END_CONFIRMATION:
            existing = (
                Message.objects.filter(
                    session=locked,
                    kind=MessageKind.INTERVIEW_END_CONFIRMATION,
                )
                .order_by("-sequence")
                .first()
            )
            if existing is None:
                raise SessionLockedError("问诊结束确认状态异常，请刷新后重试。")
            return RequestInterviewEndResult(existing, True)

        locked.last_message_sequence += 1
        patient_message = Message.objects.create(
            session=locked,
            sequence=locked.last_message_sequence,
            role=MessageRole.PATIENT,
            kind=MessageKind.INTERVIEW_END_CONFIRMATION,
            content=INTERVIEW_END_CONFIRMATION_QUESTION,
        )
        locked.interview_status = InterviewStatus.AWAITING_END_CONFIRMATION
        locked.interview_ended_at = None
        locked.save(
            update_fields=[
                "last_message_sequence",
                "interview_status",
                "interview_ended_at",
                "updated_at",
            ]
        )
        return RequestInterviewEndResult(patient_message, False)


def _decide_interview_end(
    *,
    gateway: PatientGateway | None,
    response: str,
    history: list[dict],
) -> InterviewEndDecisionOutcome:
    hashed_request = interview_end_request_hash(response=response, history=history)
    active_gateway = gateway
    try:
        active_gateway = active_gateway or get_patient_gateway()
        result = active_gateway.classify_interview_end(
            response=response,
            history=history,
        )
        if result.action not in (
            INTERVIEW_END_CONFIRM_ACTION,
            INTERVIEW_END_CONTINUE_ACTION,
            INTERVIEW_END_AMBIGUOUS_ACTION,
        ):
            raise GatewayError(
                "问诊结束判断返回了未知动作。",
                code="invalid_end_result",
            )
        return InterviewEndDecisionOutcome(
            result=result,
            request_hash=hashed_request,
            call_status=ModelCallStatus.SUCCEEDED,
        )
    except GatewayError as error:
        fallback = PatientGateway().classify_interview_end(
            response=response,
            history=history,
        )
        client = getattr(active_gateway, "client", None)
        return InterviewEndDecisionOutcome(
            result=InterviewEndResult(
                action=fallback.action,
                confidence=fallback.confidence,
                provider=(
                    getattr(client, "provider", "")
                    or os.environ.get("LLM_PROVIDER", "unavailable")
                ),
                model=(
                    getattr(client, "model", "")
                    or os.environ.get("LLM_MODEL", "unavailable")
                ),
                latency_ms=fallback.latency_ms,
            ),
            request_hash=hashed_request,
            call_status=ModelCallStatus.FAILED,
            call_error=error.code,
        )


def _save_interview_end_exchange(
    *,
    student_message: Message,
    outcome: InterviewEndDecisionOutcome,
) -> ExchangeResult:
    result = outcome.result
    with transaction.atomic():
        locked_session = SimulationSession.objects.select_for_update().get(
            pk=student_message.session_id
        )
        locked_student = Message.objects.select_for_update().get(pk=student_message.pk)
        existing = Message.objects.filter(reply_to=locked_student).first()
        if existing:
            return ExchangeResult(
                locked_student,
                existing,
                True,
                _existing_interaction_type(locked_student),
            )
        if (
            locked_session.status != SessionStatus.ACTIVE
            or locked_session.stage != SessionStage.INTERVIEW
        ):
            locked_student.response_status = ResponseStatus.FAILED
            locked_student.error_code = "session_ended"
            locked_student.save(update_fields=["response_status", "error_code"])
            raise SessionExpiredError("会话已结束，本次结束确认未写入考试记录。")
        if locked_session.interview_status != InterviewStatus.AWAITING_END_CONFIRMATION:
            locked_student.response_status = ResponseStatus.FAILED
            locked_student.error_code = "end_confirmation_not_pending"
            locked_student.save(update_fields=["response_status", "error_code"])
            raise SessionLockedError("当前没有等待回答的问诊结束确认。")

        confirmation_question = (
            Message.objects.filter(
                session=locked_session,
                kind=MessageKind.INTERVIEW_END_CONFIRMATION,
                sequence__lt=locked_student.sequence,
            )
            .order_by("-sequence")
            .first()
        )
        if confirmation_question is None:
            raise SessionLockedError("找不到本次问诊结束确认问题。")

        now = timezone.now()
        if result.action == INTERVIEW_END_CONFIRM_ACTION:
            kind = MessageKind.INTERVIEW_END_CLOSING
            content = INTERVIEW_END_CONFIRMED_RESPONSE
            interaction_type = "interview_end_confirmed"
            locked_session.interview_status = InterviewStatus.ENDED
            locked_session.interview_ended_at = now
        elif result.action == INTERVIEW_END_CONTINUE_ACTION:
            kind = MessageKind.INTERVIEW_END_CONTINUE
            content = INTERVIEW_END_CONTINUE_RESPONSE
            interaction_type = "interview_end_continued"
            locked_session.interview_status = InterviewStatus.INTERVIEWING
            locked_session.interview_ended_at = None
        else:
            kind = MessageKind.INTERVIEW_END_CONFIRMATION
            content = INTERVIEW_END_CLARIFICATION_QUESTION
            interaction_type = "interview_end_clarification"

        locked_session.last_message_sequence += 1
        patient_message = Message.objects.create(
            session=locked_session,
            sequence=locked_session.last_message_sequence,
            role=MessageRole.PATIENT,
            kind=kind,
            content=content,
            reply_to=locked_student,
        )
        locked_session.save(
            update_fields=[
                "last_message_sequence",
                "interview_status",
                "interview_ended_at",
                "updated_at",
            ]
        )
        if result.action == INTERVIEW_END_CONFIRM_ACTION:
            InterviewEndEvent.objects.create(
                session=locked_session,
                confirmation_question=confirmation_question,
                confirmation_response=locked_student,
            )
        locked_student.response_status = ResponseStatus.COMPLETED
        locked_student.error_code = outcome.call_error
        locked_student.save(update_fields=["response_status", "error_code"])
        ModelCall.objects.create(
            session=locked_session,
            student_message=locked_student,
            patient_message=patient_message,
            provider=result.provider,
            model=result.model,
            prompt_version=INTERVIEW_END_PROMPT_VERSION,
            request_hash=outcome.request_hash,
            matched_fact_codes=[],
            routed_intent=result.action,
            route_confidence=result.confidence,
            status=outcome.call_status,
            latency_ms=result.latency_ms,
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            error_code=outcome.call_error,
        )
        return ExchangeResult(
            locked_student,
            patient_message,
            False,
            interaction_type,
        )


def _resume_interview_after_end_confirmation(*, session: SimulationSession) -> None:
    with transaction.atomic():
        locked = SimulationSession.objects.select_for_update().get(pk=session.pk)
        if locked.interview_status == InterviewStatus.AWAITING_END_CONFIRMATION:
            locked.interview_status = InterviewStatus.INTERVIEWING
            locked.interview_ended_at = None
            locked.save(
                update_fields=["interview_status", "interview_ended_at", "updated_at"]
            )


def ask_patient(
    *,
    session: SimulationSession,
    student,
    content: str,
    client_message_id: str,
    gateway: PatientGateway | None = None,
) -> ExchangeResult:
    require_active_session(session=session, student=student)
    student_message, reused = _create_student_message(
        session=session,
        content=content.strip(),
        client_message_id=client_message_id,
    )
    existing_reply = Message.objects.filter(reply_to=student_message).first()
    if existing_reply:
        return ExchangeResult(
            student_message,
            existing_reply,
            reused=True,
            interaction_type=_existing_interaction_type(student_message),
        )
    if reused and student_message.response_status == ResponseStatus.PROCESSING:
        return ExchangeResult(
            student_message,
            None,
            reused=True,
            interaction_type="patient_answer",
        )

    patient_notes = session.case_version.patient_notes
    facts = _patient_facts(session) if patient_notes is None else []
    history = _conversation_history(session=session, current_message=student_message)
    patient_gateway = gateway
    interview_status = SimulationSession.objects.values_list(
        "interview_status", flat=True
    ).get(pk=session.pk)
    if (
        interview_status == InterviewStatus.AWAITING_END_CONFIRMATION
        and not student_turn_asks_patient(content)
    ):
        end_outcome = _decide_interview_end(
            gateway=patient_gateway,
            response=content.strip(),
            history=history,
        )
        return _save_interview_end_exchange(
            student_message=student_message,
            outcome=end_outcome,
        )
    try:
        physical_exam_available = bool(
            session.case_version.physical_exam.findings_text.strip()
        )
    except PhysicalExam.DoesNotExist:
        physical_exam_available = False
    fact_by_code = {fact.code: fact for fact in facts}
    patient_style = effective_patient_style(session.case_version)
    full_context = False
    result = None
    prepared_hash = request_hash(
        question=content,
        facts=facts,
        history=history,
        physical_exam_available=physical_exam_available,
    )
    try:
        patient_gateway = patient_gateway or get_patient_gateway()
        full_context = patient_gateway.answers_with_full_context
        if full_context:
            profile = getattr(session.case_version, "patient_profile", None)
            if profile and profile.opening_statement.strip():
                history = [
                    {"role": MessageRole.PATIENT, "content": profile.opening_statement.strip()},
                    *history,
                ]
            prepared_hash = request_hash(
                question=content,
                facts=facts,
                history=history,
                patient_style=patient_style,
                physical_exam_available=physical_exam_available,
                patient_notes=patient_notes,
            )
            result = patient_gateway.answer(
                question=content,
                facts=facts,
                history=history,
                patient_style=patient_style,
                physical_exam_available=physical_exam_available,
                patient_notes=patient_notes,
            )
            turn = result
        else:
            turn = patient_gateway.route(
                question=content,
                facts=facts,
                history=history,
                physical_exam_available=physical_exam_available,
            )
            if not set(turn.fact_codes).issubset(fact_by_code):
                raise GatewayError("患者规则路由返回了未知事实。", code="invalid_route_facts")
            _save_routing_call(
                student_message=student_message,
                result=turn,
                hashed_request=prepared_hash,
                status=ModelCallStatus.SUCCEEDED,
            )
    except GatewayError as error:
        student_message.response_status = ResponseStatus.FAILED
        student_message.error_code = error.code
        student_message.save(update_fields=["response_status", "error_code"])
        client = getattr(patient_gateway, "client", None)
        ModelCall.objects.create(
            session=session,
            student_message=student_message,
            provider=(
                getattr(client, "provider", "")
                or os.environ.get("LLM_PROVIDER", "unavailable")
            ),
            model=(
                getattr(client, "model", "") or os.environ.get("LLM_MODEL", "unavailable")
            ),
            prompt_version=(
                PATIENT_ANSWER_PROMPT_VERSION if full_context else PATIENT_ROUTE_PROMPT_VERSION
            ),
            request_hash=prepared_hash,
            matched_fact_codes=[],
            status=ModelCallStatus.FAILED,
            error_code=error.code,
        )
        raise ModelUnavailableError("患者模型暂时不可用，请稍后重试。") from error

    if interview_status == InterviewStatus.AWAITING_END_CONFIRMATION:
        if turn.student_turn == STUDENT_TURN_ANSWER_PATIENT:
            if result is not None:
                _save_routing_call(
                    student_message=student_message,
                    result=result,
                    hashed_request=prepared_hash,
                    status=ModelCallStatus.SUCCEEDED,
                )
            end_outcome = _decide_interview_end(
                gateway=patient_gateway,
                response=content.strip(),
                history=history,
            )
            return _save_interview_end_exchange(
                student_message=student_message,
                outcome=end_outcome,
            )
        _resume_interview_after_end_confirmation(session=session)

    if (
        physical_exam_available
        and turn.intent == PHYSICAL_EXAM_INTENT
        and turn.confidence >= 0.75
    ):
        if result is not None:
            _save_routing_call(
                student_message=student_message,
                result=result,
                hashed_request=prepared_hash,
                status=ModelCallStatus.SUCCEEDED,
            )
        follow_up_outcome = None
        if not PhysicalExamRelease.objects.filter(session=session).exists():
            questions, closing_text = effective_patient_follow_up(session.case_version)
            if questions:
                follow_up_history = [
                    *history,
                    {"role": MessageRole.STUDENT, "content": student_message.content},
                ]
                follow_up_outcome = _decide_patient_follow_up(
                    gateway=patient_gateway,
                    history=follow_up_history,
                    questions=questions,
                    current_question_index=None,
                    next_question_index=0,
                    closing_text=closing_text,
                    patient_style=effective_patient_style(session.case_version),
                )
        patient_message, interaction_type = _save_physical_exam_response(
            student_message=student_message,
            follow_up_outcome=follow_up_outcome,
        )
        return ExchangeResult(
            student_message,
            patient_message,
            reused,
            interaction_type,
        )

    # Rule-based gateways can miss terse diagnoses and plans during follow-up.
    should_continue_follow_up = turn.student_turn == STUDENT_TURN_ANSWER_PATIENT or (
        not full_context and not turn.fact_codes and not student_turn_asks_patient(content)
    )
    if should_continue_follow_up:
        follow_up_exchange = _patient_follow_up_exchange(
            session=session,
            content=content.strip(),
            client_message_id=client_message_id,
            gateway=patient_gateway,
        )
        if follow_up_exchange:
            if result is not None:
                _save_routing_call(
                    student_message=student_message,
                    result=result,
                    hashed_request=prepared_hash,
                    status=ModelCallStatus.SUCCEEDED,
                )
            return follow_up_exchange

    answer_facts = facts if full_context else [fact_by_code[code] for code in turn.fact_codes]
    if result is None and not answer_facts:
        result = GatewayResult(
            answer=(
                "具体是什么感觉，我也说不太清。"
                if PAIN_QUALITY_QUESTION.search(content)
                else "这个我不太清楚。要不我们还是聊聊我这次口腔不舒服的情况吧。"
            ),
            fact_codes=[],
            provider="rules",
            model="unknown-fact-policy-v2",
            latency_ms=1,
        )
        patient_message = _save_patient_response(
            student_message=student_message,
            result=result,
            hashed_request=request_hash(question=content, facts=[], history=history),
            call_status=ModelCallStatus.SUCCEEDED,
        )
        return ExchangeResult(
            student_message,
            patient_message,
            reused,
            "patient_answer",
        )

    if result is None:
        try:
            result = patient_gateway.answer(
                question=content,
                facts=answer_facts,
                history=history,
                patient_style=patient_style,
            )
        except GatewayError as error:
            student_message.response_status = ResponseStatus.FAILED
            student_message.error_code = error.code
            student_message.save(update_fields=["response_status", "error_code"])
            client = getattr(patient_gateway, "client", None)
            ModelCall.objects.create(
                session=session,
                student_message=student_message,
                provider=(
                    getattr(client, "provider", "")
                    or os.environ.get("LLM_PROVIDER", "unavailable")
                ),
                model=(
                    getattr(client, "model", "") or os.environ.get("LLM_MODEL", "unavailable")
                ),
                prompt_version=RULE_BASED_ANSWER_PROMPT_VERSION,
                request_hash=request_hash(
                    question=content,
                    facts=answer_facts,
                    history=history,
                    patient_style=patient_style,
                ),
                matched_fact_codes=[fact.code for fact in answer_facts],
                status=ModelCallStatus.FAILED,
                error_code=error.code,
            )
            raise ModelUnavailableError("患者模型暂时不可用，请稍后重试。") from error

    allowed_codes = {fact.code for fact in answer_facts}
    response_not_conversational = answer_repeats_written_fact(result.answer, answer_facts)
    response_validation_failed = (
        (not full_context and not result.fact_codes)
        or not set(result.fact_codes).issubset(allowed_codes)
        or _diagnosis_leaked(session, result.answer)
    )
    invalid = response_validation_failed or response_not_conversational
    if invalid:
        result = GatewayResult(
            answer=(
                "这个我说不太清。"
                if full_context
                else spoken_patient_fallback(answer_facts, question=content)
            ),
            fact_codes=[] if full_context else [fact.code for fact in answer_facts],
            provider=result.provider,
            model=result.model,
            latency_ms=result.latency_ms,
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
        )
        call_status = ModelCallStatus.FAILED
        call_error = (
            "response_validation_failed"
            if response_validation_failed
            else "response_not_conversational"
        )
    else:
        call_status = ModelCallStatus.SUCCEEDED
        call_error = ""

    patient_message = _save_patient_response(
        student_message=student_message,
        result=result,
        hashed_request=prepared_hash if full_context else request_hash(
            question=content,
            facts=answer_facts,
            history=history,
            patient_style=patient_style,
        ),
        call_status=call_status,
        call_error=call_error,
        prompt_version=(
            PATIENT_ANSWER_PROMPT_VERSION if full_context else RULE_BASED_ANSWER_PROMPT_VERSION
        ),
    )
    return ExchangeResult(student_message, patient_message, reused, "patient_answer")


def save_case_draft(
    *,
    session: SimulationSession,
    student,
    case_draft: dict,
    expected_revision: int,
) -> SimulationSession:
    if session.student_id != student.id:
        raise AssignmentUnavailableError("无权访问该问诊会话。")
    now = timezone.now()
    expired = False
    with transaction.atomic():
        locked = SimulationSession.objects.select_for_update().select_related("assignment").get(
            pk=session.pk
        )
        if _expire_if_needed(locked, now=now):
            expired = True
        elif locked.status != SessionStatus.ACTIVE or locked.stage != SessionStage.INTERVIEW:
            raise SessionLockedError("该问诊会话已经结束。")
        elif locked.case_draft_revision != expected_revision:
            raise CaseDraftConflictError("病例草稿已在其他页面更新，请刷新后继续编辑。")
        else:
            locked.case_draft = case_draft
            locked.case_draft_revision += 1
            locked.save(update_fields=["case_draft", "case_draft_revision", "updated_at"])
    if expired:
        raise SessionExpiredError("考试时间已经结束，当前内容已自动保存。")
    return locked


@dataclass(frozen=True)
class CompleteSessionResult:
    session: SimulationSession
    submission: StageSubmission
    reused: bool


def complete_session(
    *,
    session: SimulationSession,
    student,
    case_record: dict,
    expected_revision: int,
) -> CompleteSessionResult:
    if session.student_id != student.id:
        raise AssignmentUnavailableError("无权访问该问诊会话。")
    now = timezone.now()
    expired = False
    with transaction.atomic():
        locked = (
            SimulationSession.objects.select_for_update()
            .select_related("assignment", "case_version")
            .get(pk=session.pk)
        )
        existing = StageSubmission.objects.filter(
            session=locked,
            submission_type=SubmissionType.CASE_RECORD,
        ).first()
        if locked.status == SessionStatus.COMPLETED and existing:
            return CompleteSessionResult(locked, existing, True)
        if _expire_if_needed(locked, now=now):
            expired = True
        elif locked.status != SessionStatus.ACTIVE or locked.stage != SessionStage.INTERVIEW:
            raise SessionLockedError("该问诊会话已经结束。")
        elif locked.case_draft_revision != expected_revision:
            raise CaseDraftConflictError("病例草稿已在其他页面更新，请刷新后继续编辑。")
        elif Message.objects.filter(
            session=locked,
            role=MessageRole.STUDENT,
            response_status=ResponseStatus.PROCESSING,
        ).exists():
            raise SessionLockedError("仍有患者回答正在生成，请等待回答完成后再交卷。")
        elif locked.interview_status != InterviewStatus.ENDED:
            raise SessionLockedError("请先结束问诊，并明确回复患者的结束确认问题。")
        else:
            specialty_exam = ""
            if PhysicalExamRelease.objects.filter(session=locked).exists():
                try:
                    specialty_exam = PhysicalExam.objects.get(
                        version=locked.case_version
                    ).findings_text
                except PhysicalExam.DoesNotExist:
                    specialty_exam = ""
            final_record = {**case_record, "specialty_exam": specialty_exam}
            submission = StageSubmission.objects.create(
                session=locked,
                submission_type=SubmissionType.CASE_RECORD,
                payload=final_record,
            )
            locked.case_draft = case_record
            locked.case_draft_revision += 1
            locked.stage = SessionStage.COMPLETED
            locked.status = SessionStatus.COMPLETED
            locked.completed_at = now
            locked.retention_expires_at = now + timedelta(days=RETENTION_DAYS)
            locked.save(
                update_fields=[
                    "case_draft",
                    "case_draft_revision",
                    "stage",
                    "status",
                    "completed_at",
                    "retention_expires_at",
                    "updated_at",
                ]
            )
            SessionStageEvent.objects.create(
                session=locked,
                from_stage=SessionStage.INTERVIEW,
                to_stage=SessionStage.COMPLETED,
            )
    if expired:
        raise SessionExpiredError("考试时间已经结束，当前内容已自动保存。")
    generate_assessment(locked)
    return CompleteSessionResult(locked, submission, False)


def feedback_for_session(*, session: SimulationSession, student) -> dict:
    if session.student_id != student.id:
        raise AssignmentUnavailableError("无权访问该问诊反馈。")
    if session.assignment.feedback_released_at is None:
        raise FeedbackUnavailableError("教师尚未统一发布反馈。")
    assessment = generate_assessment(session)
    visible_results = list(session.score_results.filter(is_student_visible=True))
    review = latest_review(session)
    overrides = review_overrides(review)
    effective_by_code = {
        result.code: effective_score(
            result,
            review,
        )
        for result in visible_results
    }
    visible_omissions = unresolved_issues(
        session,
        assessment.omissions,
        review=review,
        student_visible_only=True,
    )
    visible_errors = unresolved_issues(
        session,
        assessment.errors,
        review=review,
        student_visible_only=True,
    )
    return {
        "session_id": str(session.id),
        "standard_diagnoses": [
            {
                "type": rule.diagnosis_type,
                "name": rule.name,
                "supporting_evidence": rule.supporting_evidence,
            }
            for rule in session.case_version.diagnosis_rules.all()
        ],
        "standard_tests": [
            {
                "code": test.code,
                "name": test.name,
                "result": test.result_text,
                "interpretation": test.teacher_interpretation,
            }
            for test in session.case_version.tests.all()
        ],
        "score": score_summary(
            session,
            student_visible_only=True,
            review=review,
        ),
        "scoring_items": [
            {
                "code": result.code,
                "label": result.label,
                "dimension": result.dimension,
                "evaluation_method": result.evaluation_method,
                "automatic_score": (
                    float(result.automatic_score)
                    if result.automatic_score is not None
                    else None
                ),
                "teacher_score": (
                    float(overrides[result.code]["score"])
                    if result.code in overrides
                    and overrides[result.code].get("score") not in (None, "")
                    else None
                ),
                "effective_score": (
                    float(effective_by_code[result.code])
                    if effective_by_code[result.code] is not None
                    else None
                ),
                "adjustment_reason": (
                    str(overrides[result.code].get("reason", ""))
                    if result.code in overrides
                    else ""
                ),
                "max_score": float(result.max_score),
                "decision": result.decision,
                "effective_decision": effective_decision(
                    result,
                    review,
                ),
                "reason": result.reason,
                "evidence_excerpt": result.evidence_excerpt,
                "standard_answer": result.standard_answer,
            }
            for result in visible_results
        ],
        "omissions": visible_omissions,
        "errors": visible_errors,
        "feedback_summary": (
            f"当前反馈包含 {len(visible_results)} 个可见评分项；"
            f"发现 {len(visible_omissions)} 个遗漏项和 "
            f"{len(visible_errors)} 个需关注项。"
        ),
        "teacher_comment": review.comment if review else "",
    }
