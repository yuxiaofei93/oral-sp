import json

from modules.simulation.gateways import (
    FOLLOW_UP_CLOSE_ACTION,
    INTERVIEW_END_CONFIRM_ACTION,
    OpenAICompatiblePatientGateway,
    PatientFact,
    spoken_patient_fallback,
)


class JsonResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def read(self):
        return json.dumps(self.payload, ensure_ascii=False).encode("utf-8")


def configure_deepseek(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.deepseek.com")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_MODEL", "deepseek-v4-flash")
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "12")


def test_spoken_fallback_answers_the_question_without_losing_fact_meaning():
    facts = [
        PatientFact(
            code="history.duration",
            patient_expression="牙龈疼痛病程约三年",
            certainty="certain",
        )
    ]

    assert spoken_patient_fallback(facts, question="疼了多久？") == "差不多有三年了。"
    assert (
        spoken_patient_fallback(facts, question="牙龈怎么不舒服？")
        == "我牙龈疼，差不多有三年了。"
    )


def test_deepseek_patient_gateway_disables_thinking_and_retries_empty_json(monkeypatch):
    configure_deepseek(monkeypatch)
    requests = []
    responses = iter(
        [
            JsonResponse(
                {
                    "model": "DeepSeek-V4-Flash-0731",
                    "choices": [{"finish_reason": "stop", "message": {"content": ""}}],
                }
            ),
            JsonResponse(
                {
                    "model": "DeepSeek-V4-Flash-0731",
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {
                                "content": (
                                    '{"answer":"差不多有三年了。",'
                                    '"fact_codes":["history.duration"]}'
                                )
                            },
                        }
                    ],
                    "usage": {"prompt_tokens": 30, "completion_tokens": 12},
                }
            ),
        ]
    )

    def fake_urlopen(request, timeout):
        requests.append((request, timeout))
        return next(responses)

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    result = OpenAICompatiblePatientGateway(provider="deepseek").answer(
        question="疼了多久？",
        facts=[
            PatientFact(
                code="history.duration",
                patient_expression="差不多有三年了。",
                certainty="known",
            )
        ],
        history=[],
        patient_style="请表现得有些紧张，但回答要简短。",
    )

    assert len(requests) == 2
    request, timeout = requests[0]
    assert request.full_url == "https://api.deepseek.com/chat/completions"
    assert timeout == 12
    assert request.headers["Authorization"] == "Bearer test-key"
    body = json.loads(request.data.decode("utf-8"))
    assert body["model"] == "deepseek-v4-flash"
    assert body["response_format"] == {"type": "json_object"}
    assert body["thinking"] == {"type": "disabled"}
    system_policy = body["messages"][0]["content"]
    runtime_data = json.loads(body["messages"][1]["content"])
    assert "请表现得有些紧张，但回答要简短。" not in system_policy
    assert "只能使用 allowed_facts 或 patient_notes 中提供的病情资料" in system_policy
    assert "patient_style 只能控制语气" in system_policy
    assert runtime_data["patient_style"] == "请表现得有些紧张，但回答要简短。"
    assert runtime_data["allowed_facts"] == [
        {
            "code": "history.duration",
            "patient_expression": "差不多有三年了。",
            "memory_state": "确定",
            "disclosure_mode": "on_question",
        }
    ]
    assert "certainty" not in body["messages"][1]["content"]
    assert result.answer == "差不多有三年了。"
    assert result.model == "DeepSeek-V4-Flash-0731"
    assert result.input_tokens == 30
    assert result.output_tokens == 12


def test_deepseek_patient_gateway_answers_contextual_question_with_fact_code(monkeypatch):
    configure_deepseek(monkeypatch)
    captured = {}

    def fake_urlopen(request, timeout):
        captured["body"] = json.loads(request.data.decode("utf-8"))
        captured["timeout"] = timeout
        return JsonResponse(
            {
                "model": "deepseek-v4-flash",
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": (
                                '{"answer":"差不多三年了。","turn_type":"ask_patient",'
                                '"fact_codes":["history.duration"],'
                                '"confidence":0.96}'
                            )
                        },
                    }
                ],
                "usage": {"prompt_tokens": 80, "completion_tokens": 10},
            }
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    result = OpenAICompatiblePatientGateway(provider="deepseek").answer(
        question="不舒服从什么时候开始的？",
        facts=[
            PatientFact(
                code="history.duration",
                standard_fact="病程约三年",
                patient_expression="差不多有三年了。",
                certainty="known",
            )
        ],
        history=[{"role": "patient", "content": "牙龈不舒服。"}],
    )

    assert captured["body"]["thinking"] == {"type": "disabled"}
    assert "只回复名称也属于 answer_patient" in captured["body"]["messages"][0]["content"]
    assert "不舒服从什么时候开始的" in captured["body"]["messages"][1]["content"]
    assert "差不多有三年了" in captured["body"]["messages"][1]["content"]
    assert result.answer == "差不多三年了。"
    assert result.fact_codes == ["history.duration"]
    assert result.confidence == 0.96
    assert result.student_turn == "ask_patient"
    assert result.input_tokens == 80


def test_deepseek_gateway_classifies_natural_interview_end_confirmation(monkeypatch):
    configure_deepseek(monkeypatch)
    captured = {}

    def fake_urlopen(request, timeout):
        del timeout
        captured["body"] = json.loads(request.data.decode("utf-8"))
        return JsonResponse(
            {
                "model": "deepseek-v4-flash",
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": '{"action":"confirm_end","confidence":0.98}'
                        },
                    }
                ],
                "usage": {"prompt_tokens": 60, "completion_tokens": 8},
            }
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    result = OpenAICompatiblePatientGateway(provider="deepseek").classify_interview_end(
        response="好的，今天就先到这里。",
        history=[
            {"role": "patient", "content": "医生，我今天的诊疗结束了吗？"},
        ],
    )

    assert captured["body"]["thinking"] == {"type": "disabled"}
    payload = json.loads(captured["body"]["messages"][1]["content"])
    assert payload["current_student_response"] == "好的，今天就先到这里。"
    assert result.action == INTERVIEW_END_CONFIRM_ACTION
    assert result.confidence == 0.98


def test_deepseek_answer_recognizes_only_confident_physical_exam_requests(monkeypatch):
    configure_deepseek(monkeypatch)
    captured = []
    responses = iter(
        [
            '{"intent":"physical_exam_request","turn_type":"ask_patient",'
            '"answer":"","fact_codes":[],"confidence":0.91}',
            '{"intent":"physical_exam_request","turn_type":"ask_patient",'
            '"answer":"您是想检查一下吗？","fact_codes":[],"confidence":0.70}',
        ]
    )

    def fake_urlopen(request, timeout):
        del timeout
        captured.append(json.loads(request.data.decode("utf-8")))
        return JsonResponse(
            {
                "model": "deepseek-v4-flash",
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": next(responses)},
                    }
                ],
            }
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    gateway = OpenAICompatiblePatientGateway(provider="deepseek")
    confident = gateway.answer(
        question="可以让我检查一下您的口腔吗？",
        facts=[],
        history=[],
        physical_exam_available=True,
    )
    uncertain = gateway.answer(
        question="是不是该看看？",
        facts=[],
        history=[],
        physical_exam_available=True,
    )

    assert confident.intent == "physical_exam_request"
    assert uncertain.intent == "patient_question"
    router_payload = json.loads(captured[0]["messages"][1]["content"])
    assert router_payload["physical_exam_available"] is True
    assert "findings_text" not in router_payload


def test_deepseek_follow_up_skips_topics_covered_anywhere_in_full_history(monkeypatch):
    configure_deepseek(monkeypatch)
    captured = {}

    def fake_urlopen(request, timeout):
        del timeout
        captured["body"] = json.loads(request.data.decode("utf-8"))
        return JsonResponse(
            {
                "model": "deepseek-v4-flash",
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": (
                                '{"action":"close","question_index":null,'
                                '"message":"好的，那我先配合做活检，等结果出来再看后续，'
                                '谢谢医生。"}'
                            )
                        },
                    }
                ],
                "usage": {"prompt_tokens": 120, "completion_tokens": 24},
            }
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    history = [
        {"role": "patient", "content": "那接下来要怎么治疗呢？"},
        {
            "role": "student",
            "content": "需要先做活体组织检查，等结果出来以后再决定治疗方案。",
        },
    ]
    result = OpenAICompatiblePatientGateway(provider="deepseek").follow_up(
        history=history,
        questions=[
            "医生，我这个是什么病啊？",
            "那接下来要怎么治疗呢？",
            "我还需要做什么化验或者检查吗？",
        ],
        current_question_index=1,
        next_question_index=2,
        eligible_question_indices=[1, 2],
        closing_text="好的，我明白了，谢谢医生。",
        patient_style="回答自然、简短。",
    )

    body = captured["body"]
    assert body["thinking"] == {"type": "disabled"}
    assert "配置的问题是需要覆盖的追问主题" in body["messages"][0]["content"]
    payload = json.loads(body["messages"][1]["content"])
    assert payload["conversation_history"] == history
    assert payload["valid_question_indices"] == [1, 2]
    assert payload["question_topics"] == [
        {"index": 1, "topic": "那接下来要怎么治疗呢？"},
        {"index": 2, "topic": "我还需要做什么化验或者检查吗？"},
    ]
    assert result.action == FOLLOW_UP_CLOSE_ACTION
    assert result.question_index is None
    assert "先配合做活检" in result.message


def test_patient_gateway_retries_a_verbatim_written_fact_as_spoken_language(monkeypatch):
    configure_deepseek(monkeypatch)
    requests = []
    responses = iter(
        [
            JsonResponse(
                {
                    "model": "deepseek-v4-flash",
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {
                                "content": (
                                    '{"answer":"嗯，牙龈疼痛病程约三年。",'
                                    '"fact_codes":["history.duration"]}'
                                )
                            },
                        }
                    ],
                }
            ),
            JsonResponse(
                {
                    "model": "deepseek-v4-flash",
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {
                                "content": (
                                    '{"answer":"差不多有三年了。",'
                                    '"fact_codes":["history.duration"]}'
                                )
                            },
                        }
                    ],
                }
            ),
        ]
    )

    def fake_urlopen(request, timeout):
        del timeout
        requests.append(json.loads(request.data.decode("utf-8")))
        return next(responses)

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    result = OpenAICompatiblePatientGateway(provider="deepseek").answer(
        question="疼了多久？",
        facts=[
            PatientFact(
                code="history.duration",
                patient_expression="牙龈疼痛病程约三年",
                certainty="certain",
            )
        ],
        history=[],
    )

    assert result.answer == "差不多有三年了。"
    assert len(requests) == 2
    assert "不得逐字复制" in requests[0]["messages"][0]["content"]
    assert any(
        "上一版回答仍在照抄" in message["content"]
        for message in requests[1]["messages"]
    )
