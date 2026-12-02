import json
from datetime import timedelta
from hashlib import sha256
from io import StringIO

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from modules.accounts.models import Role, RoleCode
from modules.cases.models import (
    CaseVersion,
    DiagnosisType,
    PhysicalExam,
    PhysicalExamAsset,
    ScoringItem,
    StoredAsset,
    VersionStatus,
)
from modules.cases.services import create_case_with_draft, publish_draft, update_draft
from modules.simulation.ai_feedback import process_next_feedback
from modules.simulation.gateways import (
    FOLLOW_UP_ASK_ACTION,
    FOLLOW_UP_CLOSE_ACTION,
    INTERVIEW_END_PROMPT_VERSION,
    PATIENT_FOLLOW_UP_PROMPT_VERSION,
    PATIENT_ROUTE_PROMPT_VERSION,
    PHYSICAL_EXAM_INTENT,
    STUDENT_TURN_ANSWER_PATIENT,
    STUDENT_TURN_ASK_PATIENT,
    FollowUpResult,
    GatewayError,
    GatewayResult,
    JsonCompletion,
    OpenAICompatibleJsonClient,
    PatientGateway,
    RoutingResult,
)
from modules.simulation.models import (
    AIFeedback,
    AssignmentStudent,
    InterviewEndEvent,
    InterviewStatus,
    Message,
    MessageKind,
    MessageRole,
    ModelCallStatus,
    PatientFollowUpProgress,
    PatientFollowUpStatus,
    PhysicalExamRelease,
    ResponseStatus,
    ScoreDecision,
    SessionAssessment,
    SessionStage,
    SessionStatus,
    SimulationSession,
    SubmissionType,
    TeacherReview,
)
from modules.simulation.reviews import create_teacher_review
from modules.simulation.scoring import generate_assessment
from modules.simulation.services import (
    AssignmentUnavailableError,
    AttemptAlreadyUsedError,
    CaseDraftConflictError,
    SessionLockedError,
    ask_patient,
    close_assignment,
    complete_session,
    create_assignment,
    request_interview_end,
    save_case_draft,
    start_session,
)
from modules.teaching.models import ClassGroup, ClassMembership

User = get_user_model()
PASSWORD = "MolarTraining!2026"


def test_local_router_only_recognizes_an_explicit_oral_examination_request():
    gateway = PatientGateway()

    request = gateway.route(
        question="可以让我检查一下您的口腔吗？",
        history=[],
        physical_exam_available=True,
    )
    symptom_question = gateway.route(
        question="您自己有看到口腔里面红肿吗？",
        history=[],
        physical_exam_available=True,
    )

    assert request.intent == "physical_exam_request"
    assert request.confidence == 1.0
    assert symptom_question.intent == "patient_question"


def test_local_router_keeps_doctor_questions_active_during_patient_follow_up():
    gateway = PatientGateway()

    patient_answer = gateway.route(
        question="需要先做活体组织检查，等结果出来以后再决定治疗方案。",
        history=[],
    )
    mixed_turn = gateway.route(
        question="需要先做活体组织检查。您有药物过敏吗？",
        history=[],
    )

    assert patient_answer.student_turn == STUDENT_TURN_ANSWER_PATIENT
    assert mixed_turn.student_turn == STUDENT_TURN_ASK_PATIENT


def make_user(identifier: str, role_code: str):
    user = User.objects.create_user(
        email=f"{identifier}@example.com",
        password=PASSWORD,
        display_name=role_code,
    )
    user.roles.add(Role.objects.get(code=role_code))
    return user


def make_exam_data(
    *,
    suffix="1",
    patient_prompt="",
    patient_follow_up_mode="disabled",
    patient_notes="牙龈疼痛病程约三年，无药物过敏。",
    avatar_asset_id="",
):
    teacher = make_user(f"1390000000{suffix}", RoleCode.TEACHER)
    student = make_user(f"1380000000{suffix}", RoleCode.STUDENT)
    case = create_case_with_draft(
        title_internal="牙龈疼痛标准病例",
        user=teacher,
    )
    draft = case.versions.get(status=VersionStatus.DRAFT)
    update_draft(
        draft=draft,
        data={
            "patient_prompt_mode": "custom" if patient_prompt else "default",
            "patient_prompt": patient_prompt,
            "patient_follow_up_mode": patient_follow_up_mode,
            "patient_notes": patient_notes,
            "patient_profile": {
                "display_name": "陈女士",
                "avatar_asset_id": avatar_asset_id,
                "opening_statement": "医生您好，我的牙龈总是疼。",
            },
            "physical_exam": {
                "findings_text": "全口牙龈红肿，探诊易出血。",
                "consent_text": "可以，麻烦您检查吧。",
            },
            "diagnosis_rules": [
                {
                    "diagnosis_type": DiagnosisType.FINAL,
                    "name": "慢性牙周炎",
                    "aliases": ["牙周炎"],
                    "supporting_evidence": ["病程长"],
                }
            ],
            "tests": [
                {
                    "code": "periodontal.probe",
                    "name": "牙周探诊",
                    "result_text": "探诊深度增加",
                    "teacher_interpretation": "支持牙周组织破坏",
                }
            ],
            "scoring_items": [
                {
                    "code": "score.history.duration",
                    "dimension": "history",
                    "label": "记录牙龈疼痛病程",
                    "max_score": "2.00",
                    "evaluation_method": "rule",
                    "matching_config": {
                        "source": "submission_keywords",
                        "fields": ["chief_complaint"],
                        "keywords": ["三年"],
                    },
                },
                {
                    "code": "score.summary",
                    "dimension": "summary",
                    "label": "病史摘要关键要素",
                    "max_score": "1.00",
                    "evaluation_method": "rule",
                    "matching_config": {
                        "source": "submission_keywords",
                        "fields": [
                            "chief_complaint", "present_illness", "past_history", "family_history"
                        ],
                        "keywords": ["牙龈疼痛", "三年"],
                        "match": "all",
                    },
                },
                {
                    "code": "score.tests",
                    "dimension": "test_plan",
                    "label": "检查选择",
                    "max_score": "2.00",
                    "evaluation_method": "rule",
                    "matching_config": {
                        "source": "tests",
                        "test_codes": ["periodontal.probe"],
                    },
                },
                {
                    "code": "score.final",
                    "dimension": "final_reasoning",
                    "label": "最终诊断",
                    "max_score": "3.00",
                    "evaluation_method": "rule",
                    "matching_config": {
                        "source": "diagnoses",
                        "diagnosis_names": ["慢性牙周炎"],
                    },
                },
                {
                    "code": "score.communication",
                    "dimension": "communication",
                    "label": "沟通质量",
                    "max_score": "1.00",
                    "evaluation_method": "teacher",
                    "matching_config": {},
                    "is_student_visible": False,
                },
            ],
        },
    )
    published = publish_draft(draft=draft, user=teacher).version
    class_group = ClassGroup.objects.create(
        code=f"CLASS-{suffix}",
        name="第一教学班",
        created_by=teacher,
    )
    ClassMembership.objects.create(class_group=class_group, student=student)
    now = timezone.now()
    assignment = create_assignment(
        title="牙周问诊练习",
        case_version=published,
        class_group=class_group,
        duration_minutes=20,
        opens_at=now - timedelta(minutes=5),
        deadline_at=now + timedelta(hours=1),
        user=teacher,
    )
    return teacher, student, assignment


def confirm_interview_end(*, session, student, client_message_id="end_confirmation_01"):
    requested = request_interview_end(session=session, student=student)
    exchange = ask_patient(
        session=session,
        student=student,
        content="是的",
        client_message_id=client_message_id,
    )
    session.refresh_from_db()
    assert requested.patient_message.content == "医生，我今天的诊疗结束了吗？"
    assert exchange.interaction_type == "interview_end_confirmed"
    assert session.interview_status == InterviewStatus.ENDED
    return exchange


@pytest.mark.django_db
def test_teacher_assignment_snapshots_roster_and_student_response_hides_answers():
    teacher, student, assignment = make_exam_data(suffix="1")
    assert AssignmentStudent.objects.filter(assignment=assignment, student=student).exists()

    client = APIClient()
    client.force_authenticate(student)
    response = client.get(reverse("student-assignment-list"))

    assert response.status_code == 200
    assert "case_title" not in response.json()[0]
    assert "difficulty" not in response.json()[0]
    assert response.json()[0]["attempt_status"] == "not_started"
    serialized = str(response.json())
    assert "慢性牙周炎" not in serialized
    assert "探诊深度增加" not in serialized

    client.force_authenticate(teacher)
    teacher_response = client.get(reverse("teacher-assignment-list"))
    assert teacher_response.status_code == 200
    assert teacher_response.json()[0]["student_count"] == 1
    assert teacher_response.json()[0]["not_started_count"] == 1
    assert teacher_response.json()[0]["active_count"] == 0

    assignment.class_group.memberships.filter(student=student).delete()
    assert AssignmentStudent.objects.filter(assignment=assignment, student=student).exists()


@pytest.mark.django_db
def test_student_assignment_list_materializes_an_expired_active_session():
    _, student, assignment = make_exam_data(suffix="9")
    session = start_session(assignment=assignment, student=student).session
    now = timezone.now()
    SimulationSession.objects.filter(pk=session.pk).update(
        started_at=now - timedelta(minutes=2),
        deadline_at=now - timedelta(minutes=1),
    )

    client = APIClient()
    client.force_authenticate(student)
    response = client.get(reverse("student-assignment-list"))

    assert response.status_code == 200
    assert response.json()[0]["attempt_status"] == "expired"
    assert response.json()[0]["session_id"] == str(session.id)
    session.refresh_from_db()
    assert session.status == SessionStatus.EXPIRED


@pytest.mark.django_db
def test_assignment_without_patient_notes_cannot_start_or_continue():
    _, student, assignment = make_exam_data()
    session = start_session(assignment=assignment, student=student).session
    CaseVersion.objects.filter(pk=assignment.case_version_id).update(patient_notes="")
    session.refresh_from_db()

    with pytest.raises(AssignmentUnavailableError, match="缺少患者病情资料"):
        start_session(assignment=assignment, student=student)
    with pytest.raises(AssignmentUnavailableError, match="缺少患者病情资料"):
        ask_patient(
            session=session,
            student=student,
            content="疼了多久？",
            client_message_id="missing_notes_01",
        )
    assert not session.messages.exists()


@pytest.mark.django_db
def test_session_start_resumes_active_but_never_grants_second_attempt():
    portrait_id = "portrait-middle-aged-female-1"
    _, student, assignment = make_exam_data(suffix="2", avatar_asset_id=portrait_id)
    first = start_session(assignment=assignment, student=student)
    second = start_session(assignment=assignment, student=student)

    assert first.created is True
    assert second.created is False
    assert second.session.id == first.session.id

    client = APIClient()
    client.force_authenticate(student)
    response = client.get(
        reverse("student-session-detail", kwargs={"session_id": first.session.id})
    )
    assert response.status_code == 200
    assert response.json()["patient_avatar_asset_id"] == portrait_id

    confirm_interview_end(session=first.session, student=student)
    complete_session(
        session=first.session,
        student=student,
        case_record=case_record_payload(correct=True),
        expected_revision=0,
    )

    first.session.refresh_from_db()
    assert first.session.status == SessionStatus.COMPLETED
    with pytest.raises(AttemptAlreadyUsedError):
        start_session(assignment=assignment, student=student)


@pytest.mark.django_db
def test_question_is_idempotent_and_sent_messages_are_immutable():
    _, student, assignment = make_exam_data(suffix="3")
    session = start_session(assignment=assignment, student=student).session

    first = ask_patient(
        session=session,
        student=student,
        content="牙龈疼痛有多久了？",
        client_message_id="question_0001",
    )
    second = ask_patient(
        session=session,
        student=student,
        content="牙龈疼痛有多久了？",
        client_message_id="question_0001",
    )

    assert first.patient_message.content
    assert second.reused is True
    assert second.patient_message.id == first.patient_message.id
    assert Message.objects.filter(session=session).count() == 2

    first.student_message.content = "试图覆盖问题"
    with pytest.raises(ValidationError):
        first.student_message.save()
    with pytest.raises(ValidationError):
        first.student_message.delete()


@pytest.mark.django_db
def test_interview_end_confirmation_controls_conversation_state_and_emits_event():
    _, student, assignment = make_exam_data(suffix="4")
    session = start_session(assignment=assignment, student=student).session

    with pytest.raises(SessionLockedError, match="请先确认结束问诊"):
        complete_session(
            session=session,
            student=student,
            case_record=case_record_payload(correct=True),
            expected_revision=0,
        )

    first_request = request_interview_end(session=session, student=student)
    repeated_request = request_interview_end(session=session, student=student)
    session.refresh_from_db()
    assert first_request.reused is False
    assert repeated_request.reused is True
    assert repeated_request.patient_message.id == first_request.patient_message.id
    assert first_request.patient_message.kind == MessageKind.INTERVIEW_END_CONFIRMATION
    assert session.interview_status == InterviewStatus.AWAITING_END_CONFIRMATION

    continued_question = ask_patient(
        session=session,
        student=student,
        content="您的牙龈疼了多久？",
        client_message_id="end_continue_question_01",
    )
    session.refresh_from_db()
    assert continued_question.interaction_type == "patient_answer"
    assert continued_question.patient_message.content
    assert session.interview_status == InterviewStatus.INTERVIEWING

    request_interview_end(session=session, student=student)
    explicit_continue = ask_patient(
        session=session,
        student=student,
        content="还没有",
        client_message_id="end_continue_answer_01",
    )
    session.refresh_from_db()
    assert explicit_continue.interaction_type == "interview_end_continued"
    assert explicit_continue.patient_message.kind == MessageKind.INTERVIEW_END_CONTINUE
    assert session.interview_status == InterviewStatus.INTERVIEWING

    request_interview_end(session=session, student=student)
    ambiguous = ask_patient(
        session=session,
        student=student,
        content="我再想想",
        client_message_id="end_ambiguous_answer_01",
    )
    session.refresh_from_db()
    assert ambiguous.interaction_type == "interview_end_clarification"
    assert ambiguous.patient_message.content == "您的意思是今天的诊疗已经结束了吗？"
    assert session.interview_status == InterviewStatus.AWAITING_END_CONFIRMATION

    confirmed = ask_patient(
        session=session,
        student=student,
        content="是的",
        client_message_id="end_confirmed_answer_01",
    )
    session.refresh_from_db()
    assert confirmed.interaction_type == "interview_end_confirmed"
    assert confirmed.patient_message.kind == MessageKind.INTERVIEW_END_CLOSING
    assert confirmed.patient_message.content == "好的，谢谢医生。"
    assert session.interview_status == InterviewStatus.ENDED
    assert session.interview_ended_at is not None
    event = InterviewEndEvent.objects.get(session=session)
    assert event.confirmation_question_id == ambiguous.patient_message.id
    assert event.confirmation_response_id == confirmed.student_message.id
    assert session.model_calls.filter(prompt_version=INTERVIEW_END_PROMPT_VERSION).count() == 3

    repeated_confirmation = ask_patient(
        session=session,
        student=student,
        content="是的",
        client_message_id="end_confirmed_answer_01",
    )
    assert repeated_confirmation.reused is True
    assert repeated_confirmation.patient_message.id == confirmed.patient_message.id

    with pytest.raises(SessionLockedError, match="问诊对话已经结束"):
        ask_patient(
            session=session,
            student=student,
            content="还能继续问吗？",
            client_message_id="question_after_interview_end_01",
        )


class UnavailableInterviewEndGateway(PatientGateway):
    def classify_interview_end(self, *, response, history):
        del response, history
        raise GatewayError("结束判断模型不可用。", code="end_model_unavailable")


@pytest.mark.django_db
def test_interview_end_confirmation_uses_conservative_fallback_when_model_fails():
    _, student, assignment = make_exam_data(suffix="4")
    session = start_session(assignment=assignment, student=student).session
    request_interview_end(session=session, student=student)

    confirmed = ask_patient(
        session=session,
        student=student,
        content="好的，今天就到这里。",
        client_message_id="fallback_end_confirmation_01",
        gateway=UnavailableInterviewEndGateway(),
    )

    session.refresh_from_db()
    assert confirmed.interaction_type == "interview_end_confirmed"
    assert session.interview_status == InterviewStatus.ENDED
    call = session.model_calls.get(prompt_version=INTERVIEW_END_PROMPT_VERSION)
    assert call.status == ModelCallStatus.FAILED
    assert call.error_code == "end_model_unavailable"


@pytest.mark.django_db
class UnsafeNarrativeGateway(PatientGateway):
    answers_with_full_context = True

    def __init__(self, answer):
        self.response = answer

    def answer(self, *, question, history, patient_style, physical_exam_available, patient_notes):
        return GatewayResult(
            answer=self.response,
            provider="test",
            model="unsafe-narrative-test",
            latency_ms=1,
        )


@pytest.mark.django_db
@pytest.mark.parametrize(("answer", "error_code"), [
    ("我得的是慢性牙周炎。", "response_validation_failed"),
    ("牙龈疼痛病程约三年，无药物过敏。", "response_not_conversational"),
])
def test_unsafe_patient_narrative_reply_is_replaced(answer, error_code):
    _, student, assignment = make_exam_data()
    session = start_session(assignment=assignment, student=student).session
    exchange = ask_patient(
        session=session,
        student=student,
        content="疼了多久？",
        client_message_id="unsafe_reply_01",
        gateway=UnsafeNarrativeGateway(answer),
    )

    assert exchange.patient_message.content == "这个我说不太清。"
    assert session.model_calls.get().error_code == error_code


@pytest.mark.django_db
def test_model_receives_the_whole_patient_narrative_without_fact_list(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("LLM_BASE_URL", "https://example.invalid")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_MODEL", "test-model")
    notes = "牙龈疼了三年，刷牙时更疼，以前洗过牙。\n\n患者记不清上次就诊时间。"
    requests = []

    def complete_json(self, *, messages, **kwargs):
        requests.append(json.loads(messages[-1]["content"]))
        return JsonCompletion(
            data={"answer": "差不多三年了，刷牙时更疼。", "fact_codes": ["history.duration"]},
            provider=self.provider,
            model=self.model,
            latency_ms=1,
        )

    monkeypatch.setattr(OpenAICompatibleJsonClient, "complete_json", complete_json)
    _, student, assignment = make_exam_data(patient_notes=notes)
    session = start_session(assignment=assignment, student=student).session
    exchange = ask_patient(
        session=session,
        student=student,
        content="疼了多久？什么时候更疼？",
        client_message_id="narrative_question_01",
    )

    [payload] = requests
    assert payload["patient_notes"] == notes
    assert "allowed_facts" not in payload
    assert exchange.patient_message.content == "差不多三年了，刷牙时更疼。"
    assert session.model_calls.count() == 1


@pytest.mark.django_db
def test_unrelated_question_uses_system_default_response_after_empty_route():
    _, student, assignment = make_exam_data(suffix="0")
    session = start_session(assignment=assignment, student=student).session

    exchange = ask_patient(
        session=session,
        student=student,
        content="你今天坐什么交通工具来的？",
        client_message_id="unrelated_question_01",
    )

    assert (
        exchange.patient_message.content
        == "这个我不太清楚。要不我们还是聊聊我这次口腔不舒服的情况吧。"
    )
    assert session.model_calls.filter(prompt_version=PATIENT_ROUTE_PROMPT_VERSION).count() == 1
    answer_call = session.model_calls.get(patient_message__isnull=False)
    assert answer_call.provider == "rules"
    assert answer_call.model == "unknown-fact-policy-v2"


@pytest.mark.django_db
def test_physical_exam_request_releases_once_reopens_and_is_traceably_scored():
    _, student, assignment = make_exam_data(suffix="9")
    session = start_session(assignment=assignment, student=student).session
    client = APIClient()
    client.force_authenticate(student)

    before = client.get(reverse("student-session-detail", kwargs={"session_id": session.id}))
    assert before.status_code == 200
    assert before.json()["physical_exam_result"] is None

    first = ask_patient(
        session=session,
        student=student,
        content="可以让我检查一下您的口腔吗？",
        client_message_id="physical_exam_request_01",
    )
    assert first.interaction_type == "physical_exam_released"
    assert first.patient_message.content == "可以，麻烦您检查吧。"
    assert first.patient_message.kind == MessageKind.PHYSICAL_EXAM_CONSENT
    release = PhysicalExamRelease.objects.get(session=session)
    assert release.trigger_message.content == "可以让我检查一下您的口腔吗？"
    assert release.result_message.kind == MessageKind.PHYSICAL_EXAM_RESULT
    assert release.result_message.role == MessageRole.SYSTEM
    assert release.result_message.content == "全口牙龈红肿，探诊易出血。"
    route_call = session.model_calls.get(prompt_version=PATIENT_ROUTE_PROMPT_VERSION)
    assert route_call.routed_intent == "physical_exam_request"
    assert float(route_call.route_confidence) == 1.0
    assert session.model_calls.filter(prompt_version="patient-answer-v5").count() == 0

    visible = client.get(reverse("student-session-detail", kwargs={"session_id": session.id}))
    assert visible.json()["physical_exam_result"]["access_reason"] == "triggered"
    assert visible.json()["physical_exam_result"]["findings_text"] == release.result_message.content

    second = ask_patient(
        session=session,
        student=student,
        content="我想再检查一下您的口腔。",
        client_message_id="physical_exam_request_02",
    )
    assert second.interaction_type == "physical_exam_reopened"
    assert second.patient_message.content == "刚才已经检查过了，您可以再查看检查结果。"
    assert PhysicalExamRelease.objects.filter(session=session).count() == 1
    assert session.messages.filter(kind=MessageKind.PHYSICAL_EXAM_RESULT).count() == 1

    class CapturingGateway(PatientGateway):
        def __init__(self):
            self.history = []

        def route(
            self,
            *,
            question,
            history,
            physical_exam_available=False,
        ):
            del question, physical_exam_available
            self.history = history
            return RoutingResult(
                confidence=1.0,
                provider="test",
                model="capturing-router",
                latency_ms=1,
            )

    capturing_gateway = CapturingGateway()
    ask_patient(
        session=session,
        student=student,
        content="牙龈疼了多久？",
        client_message_id="after_physical_exam_question_01",
        gateway=capturing_gateway,
    )
    assert release.result_message.content not in {
        item["content"] for item in capturing_gateway.history
    }

    scoring_item = ScoringItem(
        version=session.case_version,
        code="score.physical_exam",
        dimension="clinical",
        label="主动申请体格检查",
        max_score="1.00",
        evaluation_method="rule",
        matching_config={"source": "physical_exam_request"},
        display_order=99,
    )
    ScoringItem.objects.bulk_create([scoring_item])
    generate_assessment(session)
    result = session.score_results.get(code="score.physical_exam")
    assert result.automatic_score == 1
    assert result.decision == ScoreDecision.ACHIEVED
    assert result.evidence_message_ids == [
        str(release.trigger_message_id),
        str(release.consent_message_id),
        str(release.result_message_id),
    ]


class ContextAwareFollowUpGateway(PatientGateway):
    answers_with_full_context = True

    def __init__(self):
        self.route_histories = []
        self.answer_calls = 0
        self.follow_up_calls = []

    def route(self, *, question, history, physical_exam_available=False):
        del physical_exam_available
        if "检查一下" in question:
            return RoutingResult(
                confidence=1.0,
                provider="test-provider",
                model="tracking-router",
                latency_ms=1,
                intent=PHYSICAL_EXAM_INTENT,
                student_turn=STUDENT_TURN_ASK_PATIENT,
            )
        self.route_histories.append(history)
        return RoutingResult(
            confidence=1.0,
            provider="test-provider",
            model="tracking-router",
            latency_ms=1,
            student_turn=(
                STUDENT_TURN_ASK_PATIENT
                if "？" in question or "?" in question
                else STUDENT_TURN_ANSWER_PATIENT
            ),
        )

    def follow_up(
        self,
        *,
        history,
        questions,
        current_question_index,
        next_question_index,
        eligible_question_indices,
        closing_text,
        patient_style,
    ):
        del closing_text, patient_style
        self.follow_up_calls.append(
            {
                "history": history,
                "current_question_index": current_question_index,
                "next_question_index": next_question_index,
                "eligible_question_indices": eligible_question_indices,
            }
        )
        if current_question_index is None:
            return FollowUpResult(
                action=FOLLOW_UP_ASK_ACTION,
                message=questions[0],
                question_index=0,
                provider="test-provider",
                model="context-follow-up",
                latency_ms=2,
            )
        if next_question_index == 1:
            return FollowUpResult(
                action=FOLLOW_UP_ASK_ACTION,
                message="那这种情况接下来一般怎么处理呢？",
                question_index=1,
                provider="test-provider",
                model="context-follow-up",
                latency_ms=2,
            )
        assert eligible_question_indices == []
        assert any("活体组织检查" in item["content"] for item in history)
        return FollowUpResult(
            action=FOLLOW_UP_CLOSE_ACTION,
            message="好的，那我先配合做活检，等结果出来以后再看后续，谢谢医生。",
            question_index=None,
            provider="test-provider",
            model="context-follow-up",
            latency_ms=2,
        )

    def answer(self, *, question, history, patient_style, physical_exam_available, patient_notes):
        turn = self.route(
            question=question, history=history, physical_exam_available=physical_exam_available
        )
        answer = "这个我说不太清。"
        if (
            turn.intent != PHYSICAL_EXAM_INTENT
            and turn.student_turn == STUDENT_TURN_ASK_PATIENT
            and question not in ("牙龈炎", "您今天坐什么交通工具来的？")
        ):
            self.answer_calls += 1
            answer = "没有，我没有药物过敏。" if "过敏" in question else "差不多有三年了。"
        return GatewayResult(
            answer=answer,
            provider="test-provider",
            model="tracking-patient",
            latency_ms=1,
            intent=turn.intent,
            student_turn=turn.student_turn,
            confidence=turn.confidence,
        )


class TerseAnswerMisclassifiedGateway(ContextAwareFollowUpGateway):
    answers_with_full_context = False

    def route(self, *, question, history, physical_exam_available=False):
        if question in ("牙龈炎", "您今天坐什么交通工具来的？"):
            self.route_histories.append(history)
            return RoutingResult(
                confidence=0.9,
                provider="test-provider",
                model="misclassifying-router",
                latency_ms=1,
                student_turn=STUDENT_TURN_ASK_PATIENT,
            )
        return super().route(
            question=question,
            history=history,
            physical_exam_available=physical_exam_available,
        )


@pytest.mark.django_db
def test_terse_diagnosis_answer_continues_pending_patient_follow_up():
    _, student, assignment = make_exam_data(
        suffix="6",
        patient_follow_up_mode="default",
    )
    session = start_session(assignment=assignment, student=student).session
    gateway = TerseAnswerMisclassifiedGateway()
    released = ask_patient(
        session=session,
        student=student,
        content="可以检查一下您的口腔吗？",
        client_message_id="terse_answer_exam_request_01",
        gateway=gateway,
    )
    assert released.interaction_type == "physical_exam_released"
    assert session.messages.filter(
        kind=MessageKind.PATIENT_FOLLOW_UP_QUESTION,
        content="医生，我这个是什么病啊？",
    ).exists()

    answer = ask_patient(
        session=session,
        student=student,
        content="牙龈炎",
        client_message_id="terse_diagnosis_answer_01",
        gateway=gateway,
    )

    assert answer.interaction_type == "patient_follow_up"
    assert answer.patient_message.kind == MessageKind.PATIENT_FOLLOW_UP_QUESTION
    assert answer.patient_message.content == "那这种情况接下来一般怎么处理呢？"
    assert answer.patient_message.content != (
        "这个我不太清楚。要不我们还是聊聊我这次口腔不舒服的情况吧。"
    )
    assert gateway.answer_calls == 0
    assert len(gateway.follow_up_calls) == 2

    doctor_question = ask_patient(
        session=session,
        student=student,
        content="您今天坐什么交通工具来的？",
        client_message_id="question_during_follow_up_01",
        gateway=gateway,
    )

    assert doctor_question.interaction_type == "patient_answer"
    assert doctor_question.patient_message.kind == MessageKind.CHAT
    assert doctor_question.patient_message.content == (
        "这个我不太清楚。要不我们还是聊聊我这次口腔不舒服的情况吧。"
    )
    assert len(gateway.follow_up_calls) == 2
    assert PatientFollowUpProgress.objects.get(session=session).status == (
        PatientFollowUpStatus.AWAITING_ANSWER
    )


@pytest.mark.django_db
def test_patient_follow_up_skips_covered_topics_and_closes_naturally():
    _, student, assignment = make_exam_data(
        suffix="7",
        patient_follow_up_mode="default",
    )
    session = start_session(assignment=assignment, student=student).session
    gateway = ContextAwareFollowUpGateway()
    released = ask_patient(
        session=session,
        student=student,
        content="可以检查一下您的口腔吗？",
        client_message_id="follow_up_exam_request_01",
        gateway=gateway,
    )
    assert released.interaction_type == "physical_exam_released"
    messages = list(session.messages.order_by("sequence"))
    assert [message.kind for message in messages] == [
        MessageKind.CHAT,
        MessageKind.PHYSICAL_EXAM_CONSENT,
        MessageKind.PHYSICAL_EXAM_RESULT,
        MessageKind.PATIENT_FOLLOW_UP_QUESTION,
    ]
    assert messages[-1].content == "医生，我这个是什么病啊？"
    assert len(gateway.follow_up_calls) == 1
    assert session.model_calls.filter(prompt_version=PATIENT_FOLLOW_UP_PROMPT_VERSION).count() == 1

    first_answer = ask_patient(
        session=session,
        student=student,
        content="初步考虑是牙周方面的问题。",
        client_message_id="follow_up_answer_01",
        gateway=gateway,
    )
    assert first_answer.interaction_type == "patient_follow_up"
    assert first_answer.patient_message.content == "那这种情况接下来一般怎么处理呢？"
    assert len(gateway.route_histories) == 1
    assert gateway.answer_calls == 0
    assert len(gateway.follow_up_calls) == 2

    repeated = ask_patient(
        session=session,
        student=student,
        content="初步考虑是牙周方面的问题。",
        client_message_id="follow_up_answer_01",
        gateway=gateway,
    )
    assert repeated.reused is True
    assert repeated.patient_message.id == first_answer.patient_message.id
    assert session.messages.filter(
        kind=MessageKind.PATIENT_FOLLOW_UP_QUESTION,
        content="那这种情况接下来一般怎么处理呢？",
    ).count() == 1
    assert len(gateway.follow_up_calls) == 2

    doctor_question = ask_patient(
        session=session,
        student=student,
        content="需要先做活体组织检查，等结果出来以后再决定治疗方案。您有药物过敏吗？",
        client_message_id="follow_up_doctor_question_02",
        gateway=gateway,
    )
    assert doctor_question.interaction_type == "patient_answer"
    assert doctor_question.patient_message.kind == MessageKind.CHAT
    assert doctor_question.patient_message.content == "没有，我没有药物过敏。"
    assert gateway.answer_calls == 1
    assert len(gateway.follow_up_calls) == 2
    progress = PatientFollowUpProgress.objects.get(session=session)
    assert progress.status == PatientFollowUpStatus.AWAITING_ANSWER

    closing = ask_patient(
        session=session,
        student=student,
        content="检查方面就先按这个安排。",
        client_message_id="follow_up_answer_02",
        gateway=gateway,
    )
    assert closing.patient_message.kind == MessageKind.PATIENT_FOLLOW_UP_CLOSING
    assert closing.patient_message.content == (
        "好的，那我先配合做活检，等结果出来以后再看后续，谢谢医生。"
    )
    progress.refresh_from_db()
    assert progress.status == PatientFollowUpStatus.COMPLETED
    assert len(gateway.route_histories) == 3
    assert gateway.answer_calls == 1
    assert len(gateway.follow_up_calls) == 3
    assert session.messages.filter(kind=MessageKind.PATIENT_FOLLOW_UP_QUESTION).count() == 2
    assert session.model_calls.filter(prompt_version=PATIENT_FOLLOW_UP_PROMPT_VERSION).count() == 3

    normal_exchange = ask_patient(
        session=session,
        student=student,
        content="您的牙龈疼了多久？",
        client_message_id="follow_up_normal_question_01",
        gateway=gateway,
    )
    assert normal_exchange.interaction_type == "patient_answer"
    assert gateway.answer_calls == 2
    flattened_history = [item["content"] for item in gateway.route_histories[-1]]
    assert "医生，我这个是什么病啊？" in flattened_history
    assert (
        "需要先做活体组织检查，等结果出来以后再决定治疗方案。您有药物过敏吗？"
        in flattened_history
    )

    reopened = ask_patient(
        session=session,
        student=student,
        content="我想再检查一下您的口腔。",
        client_message_id="follow_up_exam_request_02",
    )
    assert reopened.interaction_type == "physical_exam_reopened"
    assert session.messages.filter(kind=MessageKind.PATIENT_FOLLOW_UP_QUESTION).count() == 2
    assert len(gateway.follow_up_calls) == 3


class UnavailableFollowUpGateway(ContextAwareFollowUpGateway):
    def follow_up(self, **kwargs):
        del kwargs
        raise GatewayError("追问模型不可用。", code="follow_up_unavailable")


@pytest.mark.django_db
def test_patient_follow_up_falls_back_to_configured_question_when_model_fails():
    _, student, assignment = make_exam_data(
        suffix="8",
        patient_follow_up_mode="default",
    )
    session = start_session(assignment=assignment, student=student).session

    released = ask_patient(
        session=session,
        student=student,
        content="可以检查一下您的口腔吗？",
        client_message_id="follow_up_fallback_exam_01",
        gateway=UnavailableFollowUpGateway(),
    )

    assert released.interaction_type == "physical_exam_released"
    assert session.messages.filter(
        kind=MessageKind.PATIENT_FOLLOW_UP_QUESTION,
        content="医生，我这个是什么病啊？",
    ).count() == 1
    call = session.model_calls.get(prompt_version=PATIENT_FOLLOW_UP_PROMPT_VERSION)
    assert call.status == ModelCallStatus.FAILED
    assert call.error_code == "follow_up_unavailable"


@pytest.mark.django_db
def test_physical_exam_stays_hidden_when_not_requested_until_feedback_release():
    _, student, assignment = make_exam_data(suffix="9")
    session = start_session(assignment=assignment, student=student).session
    client = APIClient()
    client.force_authenticate(student)

    symptom_question = ask_patient(
        session=session,
        student=student,
        content="你自己能看到牙龈红肿吗？",
        client_message_id="self_observation_question_01",
    )
    assert symptom_question.interaction_type == "patient_answer"
    assert not PhysicalExamRelease.objects.filter(session=session).exists()
    assert client.get(
        reverse("student-session-detail", kwargs={"session_id": session.id})
    ).json()["physical_exam_result"] is None

    close_assignment(assignment=assignment)
    assignment.feedback_released_at = timezone.now()
    assignment.save(update_fields=["feedback_released_at", "updated_at"])
    after_feedback = client.get(
        reverse("student-session-detail", kwargs={"session_id": session.id})
    )
    assert after_feedback.json()["physical_exam_result"]["access_reason"] == "feedback"
    assert after_feedback.json()["physical_exam_result"]["findings_text"] == (
        "全口牙龈红肿，探诊易出血。"
    )


@pytest.mark.django_db
def test_physical_exam_asset_requires_the_authorized_session_release(
    settings,
    tmp_path,
):
    settings.MEDIA_ROOT = tmp_path
    teacher, student, assignment = make_exam_data(suffix="9")
    session = start_session(assignment=assignment, student=student).session
    object_key = "physical-exam/aa/private.bin"
    stored_path = tmp_path / object_key
    stored_path.parent.mkdir(parents=True)
    stored_path.write_bytes(b"private physical exam attachment")
    stored_asset = StoredAsset.objects.create(
        object_key=object_key,
        original_name="检查附件.custom",
        content_type="application/x-custom",
        size_bytes=32,
        sha256="a" * 64,
        deidentified_confirmed=True,
        created_by=teacher,
    )
    link = PhysicalExamAsset(
        version=session.case_version,
        physical_exam=session.case_version.physical_exam,
        stored_asset=stored_asset,
        kind="attachment",
    )
    PhysicalExamAsset.objects.bulk_create([link])
    student_url = reverse(
        "student-session-physical-exam-asset-content",
        kwargs={"session_id": session.id, "asset_id": link.id},
    )

    client = APIClient()
    client.force_authenticate(student)
    assert client.get(student_url).status_code == 404
    ask_patient(
        session=session,
        student=student,
        content="请允许我检查一下您的口腔。",
        client_message_id="physical_exam_asset_request_01",
    )
    content = client.get(student_url)
    assert content.status_code == 200
    assert content["Content-Type"] == "application/octet-stream"
    assert "attachment;" in content["Content-Disposition"]

    outsider = make_user("13700000009", RoleCode.STUDENT)
    client.force_authenticate(outsider)
    assert client.get(student_url).status_code == 404

    client.force_authenticate(teacher)
    teacher_content = client.get(
        reverse(
            "teacher-session-physical-exam-asset-content",
            kwargs={"session_id": session.id, "asset_id": link.id},
        )
    )
    assert teacher_content.status_code == 200


@pytest.mark.django_db
def test_case_draft_is_versioned_and_final_record_locks_further_patient_questions():
    _, student, assignment = make_exam_data(suffix="5")
    session = start_session(assignment=assignment, student=student).session

    updated = save_case_draft(
        session=session,
        student=student,
        case_draft=case_record_payload(correct=True),
        expected_revision=0,
    )
    assert updated.case_draft_revision == 1
    with pytest.raises(CaseDraftConflictError):
        save_case_draft(
            session=session,
            student=student,
            case_draft=case_record_payload(correct=False),
            expected_revision=0,
        )

    confirm_interview_end(session=session, student=student)
    result = complete_session(
        session=session,
        student=student,
        case_record=case_record_payload(correct=True),
        expected_revision=1,
    )
    session.refresh_from_db()
    assert session.stage == SessionStage.COMPLETED
    assert result.submission.submission_type == SubmissionType.CASE_RECORD

    with pytest.raises(SessionLockedError):
        ask_patient(
            session=session,
            student=student,
            content="还有别的不舒服吗？",
            client_message_id="question_0003",
        )
    result.submission.payload = {"summary": "覆盖"}
    with pytest.raises(ValidationError):
        result.submission.save()


@pytest.mark.django_db
def test_server_expires_session_and_feedback_is_released_only_after_close():
    teacher, student, assignment = make_exam_data(suffix="6")
    session = start_session(assignment=assignment, student=student).session
    past_start = timezone.now() - timedelta(minutes=2)
    past_deadline = timezone.now() - timedelta(minutes=1)
    type(session).objects.filter(pk=session.pk).update(
        started_at=past_start,
        deadline_at=past_deadline,
    )

    client = APIClient()
    client.force_authenticate(student)
    detail = client.get(reverse("student-session-detail", kwargs={"session_id": session.id}))
    assert detail.status_code == 200
    assert detail.json()["status"] == SessionStatus.EXPIRED
    assert detail.json()["remaining_seconds"] == 0

    feedback_url = reverse("student-session-feedback", kwargs={"session_id": session.id})
    assert client.get(feedback_url).status_code == 403

    client.force_authenticate(teacher)
    close_url = reverse("teacher-assignment-close", kwargs={"assignment_id": assignment.id})
    release_url = reverse(
        "teacher-assignment-release-feedback",
        kwargs={"assignment_id": assignment.id},
    )
    assert client.post(close_url).status_code == 200
    assert client.post(release_url).status_code == 200

    client.force_authenticate(student)
    feedback = client.get(feedback_url)
    assert feedback.status_code == 200
    assert feedback.json()["standard_diagnoses"][0]["name"] == "慢性牙周炎"
    assert feedback.json()["standard_tests"][0]["name"] == "牙周探诊"


@pytest.mark.django_db
def test_student_cannot_access_another_students_session():
    _, student, assignment = make_exam_data(suffix="7")
    outsider = make_user("13899999997", RoleCode.STUDENT)
    session = start_session(assignment=assignment, student=student).session
    client = APIClient()
    client.force_authenticate(outsider)

    response = client.get(reverse("student-session-detail", kwargs={"session_id": session.id}))
    assert response.status_code == 404


@pytest.mark.django_db
def test_unpublished_case_cannot_be_assigned_through_api():
    teacher, _, assignment = make_exam_data(suffix="8")
    draft = assignment.case_version.case.versions.get(status=VersionStatus.DRAFT)
    client = APIClient()
    client.force_authenticate(teacher)
    response = client.post(
        reverse("teacher-assignment-list"),
        {
            "title": "错误任务",
            "case_version_id": str(draft.id),
            "class_group_id": str(assignment.class_group_id),
            "duration_minutes": 20,
            "opens_at": timezone.now().isoformat(),
            "deadline_at": (timezone.now() + timedelta(hours=1)).isoformat(),
        },
        format="json",
    )

    assert response.status_code == 400


@pytest.mark.django_db
def test_student_api_runs_idempotent_interview_exchange():
    _, student, assignment = make_exam_data(suffix="9")
    client = APIClient()
    client.force_authenticate(student)

    started = client.post(
        reverse("student-session-start", kwargs={"assignment_id": assignment.id})
    )
    assert started.status_code == 201
    session_id = started.json()["session"]["id"]
    assert started.json()["session"]["opening_statement"] == "医生您好，我的牙龈总是疼。"

    message_url = reverse("student-session-message", kwargs={"session_id": session_id})
    payload = {"content": "牙龈疼痛有多久？", "client_message_id": "api_question_0001"}
    first = client.post(message_url, payload, format="json")
    second = client.post(message_url, payload, format="json")

    assert first.status_code == 200
    assert first.json()["patient_message"]["content"]
    assert second.status_code == 200
    assert second.json()["reused"] is True
    assert second.json()["patient_message"]["id"] == first.json()["patient_message"]["id"]


@pytest.mark.django_db
@pytest.mark.parametrize("legacy_confirmation_pending", [False, True])
def test_student_draft_and_completion_api_are_versioned_and_idempotent(legacy_confirmation_pending):
    _, student, assignment = make_exam_data(suffix="0")
    session = start_session(assignment=assignment, student=student).session
    client = APIClient()
    client.force_authenticate(student)
    draft_url = reverse("student-session-draft", kwargs={"session_id": session.id})
    complete_url = reverse("student-session-complete", kwargs={"session_id": session.id})
    payload = case_record_payload(correct=True)

    saved = client.patch(
        draft_url,
        {"expected_revision": 0, "case_draft": payload},
        format="json",
    )
    assert saved.status_code == 200
    assert saved.json() == {"case_draft": payload, "case_draft_revision": 1}

    conflict = client.patch(
        draft_url,
        {"expected_revision": 0, "case_draft": case_record_payload(correct=False)},
        format="json",
    )
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "case_draft_conflict"

    ask_patient(
        session=session,
        student=student,
        content="请允许我检查一下您的口腔。",
        client_message_id="complete_exam_request_01",
    )
    if legacy_confirmation_pending:
        request_interview_end(session=session, student=student)
    message_count = Message.objects.filter(session=session).count()
    legacy_url = reverse("student-session-interview-end", kwargs={"session_id": session.id})
    assert client.post(legacy_url).status_code == 400
    assert Message.objects.filter(session=session).count() == message_count
    end_url = reverse("student-session-confirm-interview-end", kwargs={"session_id": session.id})
    for _ in range(2):
        response = client.post(end_url, {"confirmed": True}, format="json")
        assert response.status_code == 204

    session.refresh_from_db()
    assert session.interview_status == InterviewStatus.ENDED
    assert session.interview_ended_at is not None
    assert Message.objects.filter(session=session).count() == message_count
    event = InterviewEndEvent.objects.get(session=session)
    assert event.confirmation_question_id is None
    assert event.confirmation_response_id is None
    submitted_payload = {**payload, "specialty_exam": "客户端伪造的检查结果"}
    completed = client.post(
        complete_url,
        {"expected_revision": 1, "case_record": submitted_payload},
        format="json",
    )
    assert completed.status_code == 201
    assert completed.json()["reused"] is False
    record = completed.json()["session"]["case_record"]
    assert record["specialty_exam"] == "全口牙龈红肿，探诊易出血。"
    assert record["diagnosis"] == payload["diagnosis"]
    assert completed.json()["session"]["case_draft_revision"] == 2

    repeated = client.post(
        complete_url,
        {"expected_revision": 1, "case_record": submitted_payload},
        format="json",
    )
    assert repeated.status_code == 200
    assert repeated.json()["reused"] is True
    session.refresh_from_db()
    assert session.submissions.filter(submission_type=SubmissionType.CASE_RECORD).count() == 1

    message = client.post(
        reverse("student-session-message", kwargs={"session_id": session.id}),
        {"content": "还能继续提问吗？", "client_message_id": "after_complete_01"},
        format="json",
    )
    assert message.status_code == 409
    assert message.json()["code"] == "session_locked"


@pytest.mark.django_db
def test_student_draft_api_enforces_owner_and_timeout():
    _, student, assignment = make_exam_data(suffix="0")
    session = start_session(assignment=assignment, student=student).session
    draft_url = reverse("student-session-draft", kwargs={"session_id": session.id})
    payload = {"expected_revision": 0, "case_draft": case_record_payload(correct=True)}
    client = APIClient()

    outsider = make_user("13888888880", RoleCode.STUDENT)
    client.force_authenticate(outsider)
    assert client.patch(draft_url, payload, format="json").status_code == 404

    now = timezone.now()
    type(session).objects.filter(pk=session.pk).update(
        started_at=now - timedelta(minutes=2),
        deadline_at=now - timedelta(minutes=1),
    )
    client.force_authenticate(student)
    expired = client.patch(draft_url, payload, format="json")
    assert expired.status_code == 409
    assert expired.json()["code"] == "session_expired"
    session.refresh_from_db()
    assert session.status == SessionStatus.EXPIRED


@pytest.mark.django_db
def test_completion_api_waits_for_patient_answer():
    _, student, assignment = make_exam_data(suffix="0")
    session = start_session(assignment=assignment, student=student).session
    Message.objects.create(
        session=session,
        sequence=1,
        role=MessageRole.STUDENT,
        content="仍在等待回答的问题",
        client_message_id="api_processing_question_01",
        response_status=ResponseStatus.PROCESSING,
    )
    client = APIClient()
    client.force_authenticate(student)
    response = client.post(
        reverse("student-session-complete", kwargs={"session_id": session.id}),
        {
            "expected_revision": 0,
            "case_record": case_record_payload(correct=True),
            "confirm_interview_end": True,
        },
        format="json",
    )

    assert response.status_code == 409
    assert response.json()["code"] == "session_locked"
    assert "正在生成" in response.json()["detail"]
    session.refresh_from_db()
    assert session.status == SessionStatus.ACTIVE
    assert session.submissions.count() == 0
    assert not InterviewEndEvent.objects.filter(session=session).exists()

    session.messages.filter(role=MessageRole.STUDENT).update(
        response_status=ResponseStatus.COMPLETED
    )
    session.last_message_sequence = 1
    session.save(update_fields=["last_message_sequence", "updated_at"])
    blank_record = {field: "" for field in case_record_payload(correct=True)}
    allowed = client.post(
        reverse("student-session-complete", kwargs={"session_id": session.id}),
        {"expected_revision": 0, "case_record": blank_record, "confirm_interview_end": True},
        format="json",
    )
    assert allowed.status_code == 201
    assert allowed.json()["session"]["interview_status"] == InterviewStatus.ENDED
    assert InterviewEndEvent.objects.filter(session=session).count() == 1
    assert allowed.json()["session"]["case_record"]["diagnosis"] == ""


@pytest.mark.django_db
def test_assignment_options_only_include_teachers_published_cases_and_classes():
    teacher, _, assignment = make_exam_data(suffix="0")
    draft = assignment.case_version.case.versions.get(status=VersionStatus.DRAFT)
    update_draft(
        draft=draft,
        data={"title_internal": "牙龈疼痛标准病例（更新）"},
    )
    latest_version = publish_draft(draft=draft, user=teacher).version
    client = APIClient()
    client.force_authenticate(teacher)

    response = client.get(reverse("teacher-assignment-options"))

    assert response.status_code == 200
    assert response.json()["case_versions"] == [
        {
            "id": str(latest_version.id),
            "case_code": assignment.case_version.case.code,
            "title": "牙龈疼痛标准病例（更新）",
            "version_number": 2,
            "suggested_duration_minutes": 20,
        }
    ]
    assert response.json()["class_groups"][0]["id"] == str(assignment.class_group_id)
    assert response.json()["class_groups"][0]["student_count"] == 1

    stale_assignment = client.post(
        reverse("teacher-assignment-list"),
        {
            "title": "旧版本任务",
            "case_version_id": str(assignment.case_version_id),
            "class_group_id": str(assignment.class_group_id),
            "duration_minutes": 20,
            "opens_at": timezone.now(),
            "deadline_at": timezone.now() + timedelta(days=1),
        },
        format="json",
    )
    assert stale_assignment.status_code == 403
    assert "最新发布版本" in stale_assignment.json()["detail"]

    PhysicalExam.objects.filter(version=latest_version).update(findings_text=" \n ")
    unavailable = client.get(reverse("teacher-assignment-options"))
    assert unavailable.status_code == 200
    assert unavailable.json()["case_versions"] == []


def case_record_payload(*, correct: bool):
    answer = "未明确判断"
    return {
        "chief_complaint": "牙龈疼痛已有三年" if correct else answer,
        "present_illness": "牙龈疼痛反复发作" if correct else answer,
        "past_history": "无特殊" if correct else answer,
        "family_history": "无特殊" if correct else answer,
        "diagnosis": "考虑牙周组织疾病，最终诊断为慢性牙周炎" if correct else answer,
        "treatment": "申请牙周探诊" if correct else answer,
        "medical_advice": "定期复诊" if correct else answer,
    }


def complete_scored_session(*, session, student, correct: bool):
    if correct:
        ask_patient(
            session=session,
            student=student,
            content="牙龈疼痛有多久了？",
            client_message_id="scoring_question_01",
        )
    confirm_interview_end(session=session, student=student)
    complete_session(
        session=session,
        student=student,
        case_record=case_record_payload(correct=correct),
        expected_revision=0,
    )


@pytest.fixture
def ai_feedback_textbook(settings, tmp_path, monkeypatch):
    settings.AI_FEEDBACK_ENABLED = True
    settings.AI_TEXTBOOK_DIR = tmp_path
    monkeypatch.setenv("LLM_PROVIDER", "openai_compatible")
    monkeypatch.setenv("LLM_BASE_URL", "https://model.example.com")
    monkeypatch.setenv("LLM_API_KEY", "test-only")
    monkeypatch.setenv("LLM_MODEL", "test-model")
    passage = {
        "id": "sample-page",
        "pdf_page": 30,
        "print_page": 13,
        "sections": [["慢性牙周炎"]],
        "text": "应具体记录病程。检查结果要结合病史。",
    }
    raw = (json.dumps(passage, ensure_ascii=False) + "\n").encode()
    (tmp_path / "passages.jsonl").write_bytes(raw)
    (tmp_path / "manifest.json").write_text(json.dumps({
        "title": "测试教材",
        "schema_version": 1,
        "data": {"passages.jsonl": {"records": 1, "sha256": sha256(raw).hexdigest()}},
    }))
    return passage


@pytest.mark.django_db
def test_ai_feedback_is_available_to_the_learner_before_score_release(
    ai_feedback_textbook, monkeypatch
):
    teacher, student, assignment = make_exam_data()
    unauthorized_teacher = make_user("other-ai-teacher", RoleCode.TEACHER)
    unauthorized_student = make_user("other-ai-student", RoleCode.STUDENT)
    session = start_session(assignment=assignment, student=student).session
    client = APIClient()
    client.force_authenticate(student)
    complete_url = reverse("student-session-complete", kwargs={"session_id": session.id})
    feedback_url = reverse("student-session-feedback", kwargs={"session_id": session.id})
    ai_url = reverse("student-session-ai-feedback", kwargs={"session_id": session.id})
    review_url = reverse("teacher-session-ai-feedback", kwargs={"session_id": session.id})
    submission = {
        "case_record": case_record_payload(correct=True),
        "expected_revision": 0,
        "confirm_interview_end": True,
    }

    def fake_model(self, *, messages, **options):
        model_input = json.loads(messages[1]["content"])
        assert "score.communication" not in messages[1]["content"]
        assert "病程长" not in messages[1]["content"]
        assert "牙龈疼痛标准病例" not in messages[1]["content"]
        assert "turn:0" in model_input["evidence"]
        assert "全口牙龈红肿" not in messages[1]["content"]
        assert ai_feedback_textbook["id"] in model_input["textbook"]
        return JsonCompletion(data={"items": [
            {
                "category": "reasoning",
                "comment": "请追问具体病程。",
                "evidence_ids": ["record:present_illness"],
                "source_ids": [ai_feedback_textbook["id"]],
                "needs_review": False,
            },
            {
                "category": "record",
                "comment": "请核查既往史。",
                "evidence_ids": ["record:past_history"],
                "source_ids": [],
                "needs_review": True,
            },
        ]}, provider=self.provider, model="test-model", latency_ms=2)

    monkeypatch.setattr(OpenAICompatibleJsonClient, "complete_json", fake_model)
    assert client.post(complete_url, submission, format="json").status_code == 201
    assert client.post(complete_url, submission, format="json").status_code == 200
    assert AIFeedback.objects.count() == 1
    assert client.get(ai_url).json() == {"status": "queued", "items": [], "error_code": ""}
    assert client.get(feedback_url).status_code == 403
    assert client.get(review_url).status_code == 403
    assert process_next_feedback() == AIFeedback.Status.READY
    assert process_next_feedback() is None

    response = client.get(ai_url).json()
    assert response["status"] == "ready"
    assert [item["comment"] for item in response["items"]] == ["请追问具体病程。", "请核查既往史。"]
    assert "excerpt" not in response["items"][0]["sources"][0]
    assert response["items"][1]["needs_review"] is True
    assert client.get(feedback_url).status_code == 403
    assert client.post(ai_url, {}, format="json").status_code == 405

    client.force_authenticate(unauthorized_student)
    assert client.get(ai_url).status_code == 404
    client.force_authenticate(unauthorized_teacher)
    assert client.get(review_url).status_code == 404
    client.force_authenticate(teacher)
    state = client.get(review_url).json()
    assert state["items"][0]["sources"][0]["excerpt"] == ai_feedback_textbook["text"]
    assert client.put(review_url, {}, format="json").status_code == 405
    assert client.post(review_url, {}, format="json").status_code == 405
    close_assignment(assignment=assignment)
    release_url = reverse("teacher-assignment-release-feedback", kwargs={
        "assignment_id": assignment.id,
    })
    assert client.post(release_url, {}, format="json").status_code == 200

    client.force_authenticate(student)
    assert client.get(ai_url).json() == response
    official_feedback = client.get(feedback_url).json()
    score = official_feedback["score"]
    assert score["automatic_score"] == score["final_score"]
    assert "ai_feedback" not in official_feedback


@pytest.mark.django_db
def test_existing_submission_without_ai_job_has_no_generation_entrypoint(settings):
    teacher, student, assignment = make_exam_data()
    session = start_session(assignment=assignment, student=student).session
    settings.AI_FEEDBACK_ENABLED = False
    complete_session(
        session=session, student=student, case_record=case_record_payload(correct=True),
        expected_revision=0, confirm_interview_end=True,
    )
    client = APIClient()
    client.force_authenticate(student)
    url = reverse("student-session-ai-feedback", kwargs={"session_id": session.id})
    settings.AI_FEEDBACK_ENABLED = True
    assert client.get(url).status_code == 204
    assert client.post(url, {}, format="json").status_code == 405
    assert not AIFeedback.objects.exists()
    client.force_authenticate(teacher)
    url = reverse("teacher-session-ai-feedback", kwargs={"session_id": session.id})
    assert client.get(url).status_code == 204


@pytest.mark.django_db
@pytest.mark.parametrize("outcome", ["corrected", "partial", "failed"])
def test_ai_feedback_automatically_retries_invalid_references(
    ai_feedback_textbook, monkeypatch, caplog, outcome,
):
    _, student, assignment = make_exam_data()
    session = start_session(assignment=assignment, student=student).session
    complete_session(
        session=session, student=student, case_record=case_record_payload(correct=True),
        expected_revision=0, confirm_interview_end=True,
    )
    client = APIClient()
    client.force_authenticate(student)
    url = reverse("student-session-ai-feedback", kwargs={"session_id": session.id})
    assert client.get(url).json()["status"] == "queued"
    invalid_item = {
        "category": "reasoning",
        "comment": "引用无效的评语",
        "evidence_ids": ["turn:999"],
        "source_ids": ["invented-source"],
        "needs_review": False,
    }
    valid_item = {
        **invalid_item,
        "comment": "请核对已有的诊断依据。",
        "evidence_ids": ["record:diagnosis"],
        "source_ids": [ai_feedback_textbook["id"]],
    }
    attempts = []

    def fake_model(self, **options):
        attempts.append(client.get(url).json()["status"])
        items = [invalid_item]
        if len(attempts) == 2:
            instructions = options["messages"][0]["content"]
            assert "evidence_ids includes an ID not in the supplied keys" in instructions
            assert '"record:diagnosis"' in instructions
            assert "turn:999" not in instructions
            if outcome == "corrected":
                items = [valid_item]
        elif outcome == "partial":
            items.append(valid_item)
        return JsonCompletion(
            data={"items": items}, provider=self.provider, model="test-model", latency_ms=2
        )

    monkeypatch.setattr(OpenAICompatibleJsonClient, "complete_json", fake_model)
    expected_status = AIFeedback.Status.FAILED if outcome == "failed" else AIFeedback.Status.READY
    assert process_next_feedback() == expected_status
    assert attempts == ["running", "running"]
    assert process_next_feedback() is None
    assert "Item 1: evidence_ids includes an ID not in the supplied keys" in caplog.text
    assert "turn:999" not in caplog.text
    assert client.post(url, {}, format="json").status_code == 405
    state = client.get(url).json()
    if outcome != "failed":
        assert state["error_code"] == ""
        assert [item["comment"] for item in state["items"]] == [valid_item["comment"]]
        assert state["items"][0]["evidence"][0]["label"] == "病历 · 诊断"
    else:
        assert state == {"status": "failed", "items": [], "error_code": "invalid_feedback"}


@pytest.mark.django_db
def test_rule_scoring_is_traceable_and_marks_non_rule_items_pending():
    _, student, assignment = make_exam_data(suffix="1")
    session = start_session(assignment=assignment, student=student).session
    complete_scored_session(session=session, student=student, correct=True)

    assessment = SessionAssessment.objects.get(session=session)
    assert assessment.automatic_score == 8
    assert assessment.scored_maximum == 8
    assert assessment.maximum_score == 9
    assert assessment.provisional is True
    assert assessment.omissions == []
    assert assessment.errors == []

    fact_result = session.score_results.get(code="score.history.duration")
    assert fact_result.decision == ScoreDecision.ACHIEVED
    assert len(fact_result.evidence_submission_ids) == 1
    assert "牙龈疼痛已有三年" in fact_result.evidence_excerpt
    assert session.score_results.get(code="score.communication").decision == ScoreDecision.PENDING

    assessment.feedback_summary = "试图覆盖"
    with pytest.raises(ValidationError):
        assessment.save()


@pytest.mark.django_db
def test_missing_answers_generate_omissions_errors_and_teacher_record():
    teacher, student, assignment = make_exam_data(suffix="2")
    session = start_session(assignment=assignment, student=student).session
    complete_scored_session(session=session, student=student, correct=False)
    assessment = SessionAssessment.objects.get(session=session)

    assert assessment.automatic_score == 0
    assert assessment.scored_maximum == 8
    assert len(assessment.omissions) == 4
    assert len(assessment.errors) == 2

    client = APIClient()
    client.force_authenticate(teacher)
    rows = client.get(
        reverse("teacher-assignment-responses", kwargs={"assignment_id": assignment.id})
    )
    assert rows.status_code == 200
    assert rows.json()[0]["display_name"] == RoleCode.STUDENT
    assert rows.json()[0]["score"]["automatic_score"] == 0

    record = client.get(reverse("teacher-session-record", kwargs={"session_id": session.id}))
    assert record.status_code == 200
    assert record.json()["student_email"] == student.email
    assert [message["kind"] for message in record.json()["messages"]] == [
        MessageKind.INTERVIEW_END_CONFIRMATION,
        MessageKind.CHAT,
        MessageKind.INTERVIEW_END_CLOSING,
    ]
    assert record.json()["case_record"]["chief_complaint"] == "未明确判断"
    assert len(record.json()["assessment"]["scoring_items"]) == 5
    assert record.json()["standard_diagnoses"][0]["name"] == "慢性牙周炎"

    outsider = make_user("13999999992", RoleCode.TEACHER)
    client.force_authenticate(outsider)
    assert (
        client.get(reverse("teacher-session-record", kwargs={"session_id": session.id})).status_code
        == 404
    )

    client.force_authenticate(student)
    assert (
        client.get(reverse("teacher-session-record", kwargs={"session_id": session.id})).status_code
        == 403
    )


@pytest.mark.django_db
def test_student_feedback_contains_only_visible_scoring_details_after_release():
    teacher, student, assignment = make_exam_data(suffix="3")
    session = start_session(assignment=assignment, student=student).session
    complete_scored_session(session=session, student=student, correct=True)
    client = APIClient()
    client.force_authenticate(teacher)
    client.post(reverse("teacher-assignment-close", kwargs={"assignment_id": assignment.id}))
    client.post(
        reverse(
            "teacher-assignment-release-feedback",
            kwargs={"assignment_id": assignment.id},
        )
    )

    client.force_authenticate(student)
    feedback = client.get(
        reverse("student-session-feedback", kwargs={"session_id": session.id})
    )
    assert feedback.status_code == 200
    assert feedback.json()["score"] == {
        "automatic_score": 8.0,
        "final_score": 8.0,
        "scored_maximum": 8.0,
        "maximum_score": 8.0,
        "provisional": False,
    }
    codes = [item["code"] for item in feedback.json()["scoring_items"]]
    assert "score.communication" not in codes
    assert "score.final" in codes


@pytest.mark.django_db
def test_teacher_review_is_versioned_visible_after_release_and_then_frozen():
    teacher, student, assignment = make_exam_data(suffix="5")
    session = start_session(assignment=assignment, student=student).session
    complete_scored_session(session=session, student=student, correct=True)
    client = APIClient()
    client.force_authenticate(teacher)
    review_url = reverse("teacher-session-review", kwargs={"session_id": session.id})
    payload = {
        "scores": [
            {
                "code": "score.final",
                "score": "2.00",
                "reason": "最终诊断正确，支持依据不够完整。",
            }
        ],
    }

    created = client.post(review_url, payload, format="json")
    assert created.status_code == 201
    assert created.json()["revision"] == 1
    assert created.json()["final_score"] == 7.0
    assert created.json()["provisional"] is True
    assert client.post(review_url, payload, format="json").status_code == 200
    assert TeacherReview.objects.filter(session=session).count() == 1
    revised_reason = "补充复核依据。"
    revised_payload = {"scores": [
        {**payload["scores"][0], "reason": revised_reason},
    ]}
    revised = client.post(
        review_url,
        revised_payload,
        format="json",
    )
    assert revised.status_code == 201
    assert revised.json()["revision"] == 2
    assert revised.json()["final_score"] == 7.0
    assert revised.json()["score_overrides"]["score.final"]["score"] == "2.00"
    first_review = TeacherReview.objects.get(session=session, revision=1)
    first_review.score_overrides = {}
    with pytest.raises(ValidationError):
        first_review.save()

    record = client.get(reverse("teacher-session-record", kwargs={"session_id": session.id}))
    assert record.status_code == 200
    assert record.json()["assessment"]["final_score"] == 7.0
    final_item = next(
        item
        for item in record.json()["assessment"]["scoring_items"]
        if item["code"] == "score.final"
    )
    assert final_item["automatic_score"] == 3.0
    assert final_item["teacher_score"] == 2.0
    assert final_item["effective_score"] == 2.0
    assert record.json()["latest_review"]["revision"] == 2
    assert record.json()["latest_review"]["reviewer_id"] == str(teacher.id)
    rows = client.get(
        reverse("teacher-assignment-responses", kwargs={"assignment_id": assignment.id})
    )
    assert rows.json()[0]["score"]["final_score"] == 7.0

    client.post(reverse("teacher-assignment-close", kwargs={"assignment_id": assignment.id}))
    client.post(
        reverse(
            "teacher-assignment-release-feedback",
            kwargs={"assignment_id": assignment.id},
        )
    )
    client.force_authenticate(student)
    feedback = client.get(
        reverse("student-session-feedback", kwargs={"session_id": session.id})
    )
    assert feedback.status_code == 200
    assert feedback.json()["score"]["automatic_score"] == 8.0
    assert feedback.json()["score"]["final_score"] == 7.0
    assert "teacher_comment" not in feedback.json()
    final_feedback = next(
        item for item in feedback.json()["scoring_items"] if item["code"] == "score.final"
    )
    assert final_feedback["effective_score"] == 2.0
    assert final_feedback["effective_decision"] == ScoreDecision.PARTIAL
    assert "adjustment_reason" not in final_feedback

    client.force_authenticate(teacher)
    frozen = client.post(
        review_url,
        payload,
        format="json",
    )
    assert frozen.status_code == 409
    assert frozen.json()["code"] == "teacher_review_frozen"


@pytest.mark.django_db
def test_teacher_review_rejects_active_session_invalid_scores_and_unauthorized_users():
    teacher, student, assignment = make_exam_data(suffix="6")
    session = start_session(assignment=assignment, student=student).session
    review_url = reverse("teacher-session-review", kwargs={"session_id": session.id})
    client = APIClient()
    client.force_authenticate(teacher)
    valid_scores = {"scores": [{"code": "score.final", "score": "2.00", "reason": "复核依据"}]}
    active = client.post(review_url, valid_scores, format="json")
    assert active.status_code == 409

    complete_scored_session(session=session, student=student, correct=True)
    missing_reason = client.post(
        review_url,
        {"scores": [{"code": "score.final", "score": "2.00", "reason": ""}]},
        format="json",
    )
    assert missing_reason.status_code == 400
    invalid_score = client.post(
        review_url,
        {
            "scores": [
                {"code": "score.final", "score": "4.00", "reason": "超过满分"}
            ],
        },
        format="json",
    )
    assert invalid_score.status_code == 409

    outsider = make_user("13999999996", RoleCode.TEACHER)
    client.force_authenticate(outsider)
    assert (
        client.post(review_url, valid_scores, format="json").status_code
        == 404
    )
    client.force_authenticate(student)
    assert (
        client.post(review_url, valid_scores, format="json").status_code
        == 403
    )


@pytest.mark.django_db
def test_assignment_statistics_and_csv_export_use_latest_review_safely():
    teacher, student, assignment = make_exam_data(suffix="7")
    student.display_name = "=SUM(1,1)"
    student.save(update_fields=["display_name"])
    session = start_session(assignment=assignment, student=student).session
    complete_scored_session(session=session, student=student, correct=False)
    client = APIClient()
    client.force_authenticate(teacher)
    client.post(
        reverse("teacher-session-review", kwargs={"session_id": session.id}),
        {
            "scores": [
                {
                    "code": "score.final",
                    "score": "2.00",
                    "reason": "诊断方向接近，但依据不完整。",
                }
            ],
        },
        format="json",
    )

    statistics_url = reverse(
        "teacher-assignment-statistics",
        kwargs={"assignment_id": assignment.id},
    )
    export_url = reverse(
        "teacher-assignment-export-csv",
        kwargs={"assignment_id": assignment.id},
    )
    statistics = client.get(statistics_url)
    assert statistics.status_code == 200
    assert statistics.json()["summary"]["completion_rate"] == 100.0
    assert statistics.json()["summary"]["average_score"] == 2.0
    assert statistics.json()["summary"]["average_score_percentage"] == 22.22
    assert statistics.json()["summary"]["assessed_count"] == 1
    assert statistics.json()["frequent_omissions"][0]["count"] == 1
    assert statistics.json()["common_errors"][0]["count"] == 1

    exported = client.get(export_url)
    assert exported.status_code == 200
    assert exported["Content-Type"].startswith("text/csv")
    assert exported.content.startswith("\ufeff".encode())
    csv_text = exported.content.decode("utf-8-sig")
    assert "学生姓名,邮箱,作答状态" in csv_text
    assert "'=SUM(1,1)" in csv_text
    assert student.email in csv_text
    assert "教师评语" not in csv_text
    assert ",0.0,2.0,8.0,9.0,是," in csv_text

    outsider = make_user("13999999997", RoleCode.TEACHER)
    client.force_authenticate(outsider)
    assert client.get(statistics_url).status_code == 404
    assert client.get(export_url).status_code == 404
    client.force_authenticate(student)
    assert client.get(statistics_url).status_code == 403
    assert client.get(export_url).status_code == 403


@pytest.mark.django_db
def test_forced_collection_starts_retention_period_at_session_end():
    _, student, assignment = make_exam_data(suffix="8")
    session = start_session(assignment=assignment, student=student).session

    close_assignment(assignment=assignment)

    session.refresh_from_db()
    assert session.status == SessionStatus.EXPIRED
    assert session.completed_at is not None
    assert session.retention_expires_at == session.completed_at + timedelta(days=180)


@pytest.mark.django_db
def test_retention_command_previews_then_deletes_only_safe_expired_data():
    teacher, student, assignment = make_exam_data(suffix="8")
    completed = start_session(assignment=assignment, student=student).session
    complete_scored_session(session=completed, student=student, correct=True)
    completed.refresh_from_db()
    create_teacher_review(
        session=completed,
        reviewer=teacher,
        scores=[{"code": "score.final", "score": "2.00", "reason": "复核记录"}],
    )
    now = timezone.now()
    type(assignment).objects.filter(pk=assignment.pk).update(deadline_at=now - timedelta(seconds=1))
    type(completed).objects.filter(pk=completed.pk).update(
        retention_expires_at=now - timedelta(seconds=1)
    )

    _, stale_student, stale_assignment = make_exam_data(suffix="9")
    stale = start_session(assignment=stale_assignment, student=stale_student).session
    type(stale).objects.filter(pk=stale.pk).update(
        started_at=now - timedelta(minutes=2),
        deadline_at=now - timedelta(minutes=1),
        retention_expires_at=now - timedelta(seconds=1),
    )

    preview_output = StringIO()
    call_command("purge_expired_simulation_data", stdout=preview_output)
    assert "待落库的超时会话：1" in preview_output.getvalue()
    assert "可清理会话：1" in preview_output.getvalue()
    assert "预览模式：未修改任何数据" in preview_output.getvalue()
    assert type(completed).objects.filter(pk=completed.pk).exists()
    stale.refresh_from_db()
    assert stale.status == SessionStatus.ACTIVE

    execute_output = StringIO()
    call_command("purge_expired_simulation_data", execute=True, stdout=execute_output)
    assert "已落库超时会话 1 个" in execute_output.getvalue()
    assert "已删除会话 1 个" in execute_output.getvalue()
    assert not type(completed).objects.filter(pk=completed.pk).exists()
    assert not TeacherReview.objects.filter(session_id=completed.id).exists()
    stale.refresh_from_db()
    assert stale.status == SessionStatus.EXPIRED
    assert stale.retention_expires_at == stale.completed_at + timedelta(days=180)


@pytest.mark.django_db
def test_session_cannot_finish_while_patient_answer_is_processing():
    _, student, assignment = make_exam_data(suffix="4")
    session = start_session(assignment=assignment, student=student).session
    Message.objects.create(
        session=session,
        sequence=1,
        role=MessageRole.STUDENT,
        content="仍在等待回答的问题",
        client_message_id="processing_question_01",
        response_status=ResponseStatus.PROCESSING,
    )

    with pytest.raises(SessionLockedError, match="正在生成"):
        complete_session(
            session=session,
            student=student,
            case_record=case_record_payload(correct=True),
            expected_revision=0,
        )
