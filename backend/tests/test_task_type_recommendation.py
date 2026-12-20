import json

import httpx
import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app.core.config import Settings
from app.services import task_type_recommendation as service

HTTP_CLIENT = httpx.Client


def provider(monkeypatch, answer, status=200):
    requests = []
    def handle(request):
        requests.append(request)
        return httpx.Response(status, json={"answers": {"task_type": answer}, "model": "subq-snap-1.3", "usage": {"input_tokens": 42}})
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: HTTP_CLIENT(transport=httpx.MockTransport(handle), **kwargs))
    return requests


@pytest.mark.parametrize("confidence,choice,reason,id", [
    (0.83, "type_7", "recommended", 7), (0.829, "type_7", "low_confidence", None),
    (0.99, "none", "no_match", None), (0.99, "type_999", "invalid_response", None),
    (True, "type_7", "invalid_response", None), (1.1, "type_7", "invalid_response", None),
])
def test_provider_boundary(monkeypatch, confidence, choice, reason, id):
    requests = provider(monkeypatch, {"type": "choice", "choice": choice, "confidence": confidence,
                                      "probabilities": {"type_7": 0.99, "none": 0.01}})
    result = service.recommend("Practise piano", [(7, "learning/music"), (1, "unspecified")], Settings(subq_api_key="test-secret"))
    assert (result.reason, result.task_type_id) == (reason, id)
    sent = json.loads(requests[0].content)
    assert str(requests[0].url) == "https://api.subq.ai/v1/systemone"
    assert sent["model"] == "subq-snap-1.3"
    assert sent["state"] == {"name": "Practise piano"}
    assert sent["questions"]["task_type"]["criteria"] == {"type_7": "learning/music", "none": "None of these Task Types suitably classifies the entered name."}
    assert requests[0].headers["Authorization"] == "Bearer test-secret"


@pytest.mark.parametrize("name,count,key,reason", [("", 1, "key", "empty_name"), ("name", 0, "key", "no_categories"), ("name", 255, "key", "category_limit"), ("name", 1, None, "unavailable")])
def test_suppression_makes_no_provider_request(monkeypatch, name, count, key, reason):
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: pytest.fail("unexpected request"))
    assert service.recommend(name, [(i, f"type{i}") for i in range(count)], Settings(subq_api_key=key)).reason == reason


def test_trace_contains_result_usage_and_failure_without_credentials(monkeypatch):
    exporter = InMemorySpanExporter()
    tracing = TracerProvider()
    tracing.add_span_processor(SimpleSpanProcessor(exporter))
    tracer = tracing.get_tracer("test")
    monkeypatch.setattr(service.trace, "get_tracer", lambda name: tracer)
    provider(monkeypatch, {"type": "choice", "choice": "type_7", "confidence": .91})
    service.recommend("Practise piano", [(7, "learning/music")], Settings(subq_api_key="test-secret"))
    spans = {span.name: span for span in exporter.get_finished_spans()}
    attributes, call = spans["task_type.recommendation"].attributes, spans["subq.decision"]
    assert call.parent.span_id == spans["task_type.recommendation"].context.span_id
    assert attributes["recommendation.reason"] == "recommended"
    assert attributes["recommendation.method"] == "subq"
    assert call.attributes["llm.provider"] == "subq"
    assert call.attributes["llm.model_name"] == "subq-snap-1.3"
    assert call.attributes["subq.stage"] == "task_type"
    assert call.attributes["llm.token_count.prompt"] == 42
    assert "llm.token_count.completion" not in call.attributes
    assert "input.value" not in call.attributes
    assert "test-secret" not in str(attributes) + str(call.attributes)
    assert json.loads(attributes["input.value"]) == {"name": "Practise piano", "task_types": ["learning/music"]}
    exporter.clear()
    provider(monkeypatch, {}, 503)
    assert service.recommend("Name", [(7, "learning/music")], Settings(subq_api_key="test-secret")).reason == "unavailable"
    failed = {span.name: span for span in exporter.get_finished_spans()}["subq.decision"]
    assert failed.status.description == "SubQ decision unavailable"
    assert "test-secret" not in str(failed.attributes) + str(failed.events)
    tracing.shutdown()


def test_endpoint_reads_catalog_and_never_assigns(client, monkeypatch):
    created = client.post("/task-types", json={"name": "learning/music"}).json()
    received = []
    def recommend(name, candidates, settings, **context):
        received.append((name, candidates, context))
        return service.Recommendation(reason="recommended", task_type_id=created["id"], confidence=.9)
    monkeypatch.setattr("app.api.routes.task_type_recommendations.recommend", recommend)
    before = client.get("/task-types").json()
    result = client.post("/task-types/recommendation", json={"name": "Practise piano", "picker_query": "learning", "linked_task_name": "Daily practice"})
    assert result.status_code == 200
    assert received[0][2] == {"picker_query": "learning", "linked_task_name": "Daily practice"}
    assert (created["id"], "learning/music") in received[0][1]
    assert client.get("/task-types").json() == before


@pytest.mark.parametrize("text", [" Learning / READING ", "readng"])
def test_clear_match_skips_provider(monkeypatch, text):
    requests = provider(monkeypatch, {})
    result = service.recommend(text, [(7, "learning/reading"), (8, "writing")], Settings(subq_api_key="test"))
    assert result.task_type_id == 7 and not requests


@pytest.mark.parametrize("text", ["reading", "other/reading", "unspecified"])
def test_no_guess_without_provider(text):
    candidates = [(7, "learning/reading"), (8, "work/reading"), (1, "unspecified")]
    assert service.recommend(text, candidates, Settings(subq_api_key=None)).task_type_id is None


def test_combined_context_is_one_request(monkeypatch):
    requests = provider(monkeypatch, {"type": "choice", "choice": "type_7", "confidence": .93})
    result = service.recommend("Scales", [(7, "learning/music"), (8, "scales")], Settings(subq_api_key="test"),
                               picker_query="learning", linked_task_name="Practice piano")
    assert result.task_type_id == 7
    assert len(requests) == 1
    assert json.loads(requests[0].content)["state"] == {
        "name": "Scales", "picker_query": "learning", "linked_task_name": "Practice piano"}


def test_query_only_and_linked_name_only(monkeypatch):
    requests = provider(monkeypatch, {"type": "choice", "choice": "type_7", "confidence": .93})
    for context in ({"picker_query": "piano"}, {"linked_task_name": "Practice piano"}):
        assert service.recommend("", [(7, "learning/music")], Settings(subq_api_key="test"), **context).task_type_id == 7
        assert json.loads(requests[-1].content)["state"] == context
