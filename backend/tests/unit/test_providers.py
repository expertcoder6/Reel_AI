"""Adapter request/response handling against simulated HTTP. These do NOT prove the real APIs work."""
import json
import logging

import httpx
import pytest

from app.core.config import Settings
from app.core.exceptions import AppError
from app.media.ffmpeg import FFmpeg
from app.providers.avatar.magic_hour import MagicHourAvatar
from app.providers.base import AvatarRequest, VideoRequest
from app.providers.http import ProviderHTTP, download
from app.providers.llm.gemini import GeminiLLM
from app.providers.registry import ProviderRegistry
from app.providers.speech.elevenlabs import ElevenLabsSpeech
from app.providers.video.agnes import AgnesVideo
from app.providers.video.byteplus import BytePlusVideo
from app.providers.video.magic_hour import MagicHourVideo

SETTINGS = Settings(agnes_api_key="k", agnes_video_model="agnes-video-2.5-flash", byteplus_api_key="k",
                    byteplus_video_model="m", magic_hour_api_key="k", elevenlabs_api_key="k",
                    elevenlabs_voice_id="voice1", gemini_api_key="k", gemini_model="g", max_provider_retries=0)
GEMINI_BRIEF = {"prompt": "test", "target_duration_seconds": 4,
                "max_scene_duration_seconds": 12, "max_scenes": 20}
REQUEST = VideoRequest("a cup", 5.2, "16:9", "720p")


def transport(handler, log):
    def inner(request):
        log.append(request)
        return handler(request)

    return httpx.MockTransport(inner)


def test_agnes_submit_and_poll():
    log = []
    def handler(r):
        if r.method == "POST":
            return httpx.Response(200, json={"video_id": "v1"})
        return httpx.Response(200, json={"status": "completed", "url": "https://cdn.test/v.mp4"})
    settings = SETTINGS.model_copy(update={"agnes_base_url": "https://apihub.agnes-ai.com/v1"})
    provider = AgnesVideo(settings, transport(handler, log))
    assert provider.info.model == "agnes-video-2.5-flash"
    assert provider.info.capabilities.aspect_ratios == ("21:9", "16:9", "4:3", "1:1", "3:4", "9:16")
    assert provider.submit(VideoRequest("a cup", 5, "16:9", "720p")) == "v1"
    body = json.loads(log[0].content)
    assert body["model"] == "agnes-video-2.5-flash" and body["seconds"] == "5" and body["size"] == "720P"
    assert log[0].url.path == "/v1/videos" and log[0].headers["Authorization"] == "Bearer k"
    assert provider.poll("v1").result_url.endswith("v.mp4")
    assert log[1].url.path == "/agnesapi" and log[1].url.params["video_id"] == "v1"


def test_agnes_trial_submission_does_not_retry_transient_failure():
    log = []
    settings = SETTINGS.model_copy(update={"agnes_billing": "trial", "max_provider_retries": 2})
    provider = AgnesVideo(
        settings, transport(lambda r: httpx.Response(429), log))
    with pytest.raises(AppError) as error:
        provider.submit(VideoRequest("a person", 4, "16:9", "720p"))
    assert error.value.code == "RATE_LIMITED"
    assert len(log) == 1


@pytest.mark.parametrize("duration", [3, 13, 5.2])
def test_agnes_rejects_unsupported_duration_without_submitting(duration):
    log = []
    provider = AgnesVideo(SETTINGS, transport(lambda r: httpx.Response(200, json={"video_id": "v1"}), log))
    with pytest.raises(AppError) as error:
        provider.submit(VideoRequest("a cup", duration, "16:9", "720p"))
    assert error.value.code == "UNSUPPORTED_CAPABILITY"
    assert log == []


def test_agnes_failed_task_surfaces_sanitized_provider_error():
    provider = AgnesVideo(
        SETTINGS,
        transport(lambda r: httpx.Response(
            200, json={"status": "failed", "error": {"message": "Invalid request; token=do-not-show"}}), []))
    result = provider.poll("v1")
    assert result.state == "failed"
    assert "Invalid request" in result.error
    assert "do-not-show" not in result.error


def test_byteplus_submit_and_poll():
    log = []
    def handler(r):
        if r.method == "POST":
            return httpx.Response(200, json={"id": "cgt-1"})
        return httpx.Response(200, json={"status": "succeeded", "content": {"video_url": "https://c.test/a"}})
    provider = BytePlusVideo(SETTINGS, transport(handler, log))
    assert provider.info.capabilities.reference_images is False
    assert provider.submit(REQUEST) == "cgt-1"
    assert log[0].url.path == "/api/v3/contents/generations/tasks"
    assert json.loads(log[0].content)["generate_audio"] is False
    assert provider.poll("cgt-1").state == "succeeded"
    assert provider.poll("../x").state == "failed"


def test_registry_logs_adapter_and_mode_without_secrets(tmp_path, caplog):
    settings = Settings(video_provider="mock", gemini_api_key="never-log-this")
    registry = ProviderRegistry(settings, FFmpeg(), tmp_path)
    with caplog.at_level(logging.INFO, logger="app.providers.registry"):
        provider = registry.get("video")
    assert type(provider).__name__ == "MockVideo"
    assert "provider=mock_video adapter=MockVideo mode=mock" in caplog.text
    assert "never-log-this" not in caplog.text


def test_registry_logs_real_adapter_mode_without_secrets(tmp_path, caplog):
    settings = Settings(video_provider="agnes", agnes_api_key="never-log-this",
                        agnes_video_model="agnes-video-2.5-flash")
    registry = ProviderRegistry(settings, FFmpeg(), tmp_path)
    with caplog.at_level(logging.INFO, logger="app.providers.registry"):
        provider = registry.get("video")
    assert type(provider).__name__ == "AgnesVideo"
    assert "provider=agnes adapter=AgnesVideo mode=real" in caplog.text
    assert "never-log-this" not in caplog.text


def test_magic_hour_upload_then_create(tmp_path):
    log = []
    def handler(r):
        if r.url.path == "/v1/files/upload-urls":
            return httpx.Response(200, json={"items": [
                {"upload_url": "https://up.test/i", "file_path": "api/i.png"},
                {"upload_url": "https://up.test/a", "file_path": "api/a.mp3"}]})
        if r.method == "PUT":
            return httpx.Response(200)
        if r.method == "POST":
            return httpx.Response(200, json={"id": "p1", "credits_charged": 5})
        return httpx.Response(200, json={"status": "complete", "downloads": [{"url": "https://d.test/v"}]})
    (tmp_path / "i.png").write_bytes(b"i")
    (tmp_path / "a.mp3").write_bytes(b"a")
    provider = MagicHourAvatar(SETTINGS, transport(handler, log))
    request = AvatarRequest(tmp_path / "i.png", tmp_path / "a.mp3", 3.0, "16:9", "720p", "scene-1")
    assert provider.submit(request) == "p1"
    create = log[-1]
    assert create.headers["Idempotency-Key"] == "scene-1"
    assert json.loads(create.content)["end_seconds"] == 3.0
    assert json.loads(create.content)["resolution"] == "480p"
    assert "authorization" not in log[1].headers  # no API key sent to the upload host
    assert provider.poll("p1").result_url == "https://d.test/v"


def test_magic_hour_video_estimates_and_submits_ltx_at_480p():
    log = []

    def handler(request):
        if request.url.path == "/v1/estimate/video":
            return httpx.Response(200, json={"estimated_credits": 144})
        if request.method == "POST":
            return httpx.Response(200, json={"id": "p-video", "credits_charged": 144})
        return httpx.Response(200, json={"status": "complete",
                                         "downloads": [{"url": "https://cdn.test/video.mp4"}],
                                         "credits_charged": 144})

    provider = MagicHourVideo(SETTINGS, transport(handler, log))
    request = VideoRequest("a moving scene", 5.2, "16:9", "720p", idempotency_key="scene-attempt-1")
    assert provider.info.model == "ltx-2.5"
    assert provider.info.capabilities.resolutions == ("480p",)
    assert provider.estimate_credits(request) == 144
    assert provider.submit(request) == "p-video"
    estimate, submit = log[:2]
    assert estimate.url.path == "/v1/estimate/video"
    assert estimate.url.params["tool"] == "text-to-video"
    assert estimate.url.params["model"] == "ltx-2.5"
    assert estimate.url.params["resolution"] == "480p"
    assert estimate.url.params["end_seconds"] == "6"
    assert estimate.url.params["audio"] == "true"
    body = json.loads(submit.content)
    assert body == {"model": "ltx-2.5", "resolution": "480p", "end_seconds": 6,
                    "aspect_ratio": "16:9", "audio": True, "style": {"prompt": "a moving scene"}}
    assert submit.headers["Idempotency-Key"] == "scene-attempt-1"
    assert provider.poll("p-video").credits_charged == 144
    assert provider.poll("p-video").result_url == "https://cdn.test/video.mp4"



def test_magic_hour_native_audio_can_be_disabled_for_elevenlabs_narration():
    log = []

    def handler(request):
        if request.url.path == "/v1/estimate/video":
            return httpx.Response(200, json={"estimated_credits": 120})
        return httpx.Response(200, json={"id": "p-silent"})

    provider = MagicHourVideo(SETTINGS, transport(handler, log))
    request = VideoRequest("a scene", 5, "16:9", "480p", idempotency_key="scene-1",
                           generate_audio=False)
    assert provider.estimate_credits(request) == 120
    assert provider.submit(request) == "p-silent"
    assert log[0].url.params["audio"] == "false"
    assert json.loads(log[1].content)["audio"] is False

def test_magic_hour_video_rejects_missing_idempotency_key():
    provider = MagicHourVideo(SETTINGS, transport(lambda request: httpx.Response(200, json={"id": "p"}), []))
    with pytest.raises(AppError) as error:
        provider.submit(VideoRequest("a scene", 5, "16:9", "480p"))
    assert error.value.code == "VALIDATION_ERROR"


def test_magic_hour_video_rejects_undocumented_task_status():
    provider = MagicHourVideo(
        SETTINGS,
        transport=transport(lambda request: httpx.Response(200, json={"status": "draft"}), []),
    )
    with pytest.raises(AppError) as error:
        provider.poll("p-video")
    assert error.value.code == "PROVIDER_BAD_RESPONSE"



def test_magic_hour_lip_sync_uploads_exact_audio_and_uses_documented_request(tmp_path):
    log = []
    def handler(request):
        log.append(request)
        if request.url.path == "/v1/files/upload-urls":
            return httpx.Response(200, json={"items": [
                {"upload_url": "https://up.test/video", "file_path": "api-assets/v.mp4"},
                {"upload_url": "https://up.test/audio", "file_path": "api-assets/a.mp3"},
            ]})
        if request.method == "PUT":
            return httpx.Response(200)
        if request.url.path == "/v1/lip-sync":
            return httpx.Response(200, json={"id": "lip-sync-1"})
        raise AssertionError(f"Unexpected mocked request: {request.method} {request.url}")

    video, audio = tmp_path / "scene.mp4", tmp_path / "narration.mp3"
    video.write_bytes(b"mock-video")
    audio.write_bytes(b"mock-elevenlabs-audio")
    settings = SETTINGS.model_copy(update={"magic_hour_lip_sync_credits_per_frame": None})
    provider = MagicHourAvatar(settings, transport(handler, log))
    assert provider.estimate_lip_sync_credits(5) == 60
    task_id = provider.submit_lip_sync(video, audio, 5, "scene-lipsync-v1")
    request = next(r for r in log if r.url.path == "/v1/lip-sync")
    body = json.loads(request.content)
    assert task_id == "lip-sync-1"
    assert request.headers["Idempotency-Key"] == "scene-lipsync-v1"
    assert body == {"start_seconds": 0, "end_seconds": 5, "max_fps_limit": 12,
                    "assets": {"audio_file_path": "api-assets/a.mp3",
                               "video_source": "file", "video_file_path": "api-assets/v.mp4"},
                    "style": {"generation_mode": "lite"}}


def test_magic_hour_lip_sync_cost_uses_published_lite_rate_and_allows_override():
    published = MagicHourAvatar(SETTINGS.model_copy(update={
        "magic_hour_lip_sync_credits_per_frame": None}), transport(lambda _: httpx.Response(500), []))
    assert published.estimate_lip_sync_credits(5, max_fps=12) == 60
    configured = SETTINGS.model_copy(update={"magic_hour_lip_sync_credits_per_frame": 1.5})
    provider = MagicHourAvatar(configured, transport(lambda _: httpx.Response(500), []))
    assert provider.estimate_lip_sync_credits(5, max_fps=12) == 90

def test_magic_hour_avatar_rejects_undocumented_task_status():
    provider = MagicHourAvatar(
        SETTINGS,
        transport=transport(lambda request: httpx.Response(200, json={"status": "draft"}), []),
    )
    with pytest.raises(AppError) as error:
        provider.poll("p-avatar")
    assert error.value.code == "PROVIDER_BAD_RESPONSE"


@pytest.mark.parametrize("provider_type,task_id", [
    (MagicHourVideo, "p-video"),
    (MagicHourAvatar, "p-avatar"),
])
def test_magic_hour_rejects_invalid_reported_credits(provider_type, task_id):
    provider = provider_type(
        SETTINGS,
        transport=transport(lambda request: httpx.Response(200, json={
            "status": "complete", "downloads": [{"url": "https://cdn.test/video.mp4"}],
            "credits_charged": "not-a-number",
        }), []),
    )
    with pytest.raises(AppError) as error:
        provider.poll(task_id)
    assert error.value.code == "PROVIDER_BAD_RESPONSE"


def test_elevenlabs_writes_audio(tmp_path):
    log = []
    provider = ElevenLabsSpeech(SETTINGS, transport(lambda r: httpx.Response(200, content=b"ID3x"), log))
    provider.synthesize("hello", "English", "", tmp_path / "o.mp3")
    assert (tmp_path / "o.mp3").read_bytes() == b"ID3x"
    assert log[0].url.path == "/v1/text-to-speech/voice1" and log[0].headers["xi-api-key"] == "k"


@pytest.mark.parametrize(("model", "characters", "expected"), [
    ("eleven_multilingual_v2", 17, 17),
    ("eleven_v3", 17, 17),
    ("eleven_flash_v2_5", 17, 8.5),
    ("eleven_turbo_v2_5", 17, 8.5),
])
def test_elevenlabs_credit_estimate_uses_published_model_rate(model, characters, expected):
    settings = SETTINGS.model_copy(update={"elevenlabs_model": model})
    provider = ElevenLabsSpeech(settings, transport=transport(lambda _: httpx.Response(500), []))
    assert provider.estimate_credits(characters) == expected


def test_elevenlabs_unknown_model_cost_stays_unknown_and_custom_rate_is_explicit():
    unknown = SETTINGS.model_copy(update={"elevenlabs_model": "custom-model"})
    provider = ElevenLabsSpeech(unknown, transport=transport(lambda _: httpx.Response(500), []))
    assert provider.estimate_credits(100) is None

    configured = unknown.model_copy(update={"elevenlabs_credits_per_character": 0.75})
    provider = ElevenLabsSpeech(configured, transport=transport(lambda _: httpx.Response(500), []))
    assert provider.estimate_credits(100) == 75


@pytest.mark.parametrize("text", ["not json", '{"title": "x"}', "[]"])
def test_gemini_rejects_bad_output(text):
    reply = {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": text}]}}]}
    provider = GeminiLLM(SETTINGS, transport(lambda r: httpx.Response(200, json=reply), []))
    with pytest.raises(AppError) as error:
        provider.generate_storyboard(GEMINI_BRIEF)
    assert error.value.code == "PROVIDER_BAD_RESPONSE"


def gemini_reply():
    board = {
        "title": "A test",
        "concept": "Test",
        "video_type": "cinematic",
        "language": "English",
        "target_duration_seconds": 4,
        "scenes": [{"scene_id": "not-a-persistent-id", "scene_number": 1,
                    "scene_type": "cinematic", "duration_seconds": 4,
                    "visual_prompt": "A quiet sunrise", "voiceover_text": "Good morning."}],
    }
    return {"responseId": "mock-response", "modelVersion": "mock-model",
            "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 20,
                               "totalTokenCount": 30},
            "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": json.dumps(board)}]}}]}


def test_gemini_valid_response_uses_structured_schema_and_sanitized_diagnostics():
    log = []
    settings = SETTINGS.model_copy(update={"gemini_model": "gemini-3.8-flash"})
    provider = GeminiLLM(settings, transport(lambda r: httpx.Response(200, json=gemini_reply()), log))
    board = provider.generate_storyboard({**GEMINI_BRIEF, "prompt": "safe brief"})
    body = json.loads(log[0].content)
    schema = body["generationConfig"]["responseJsonSchema"]
    assert board.title == "A test"
    assert len(board.scenes[0].scene_id) == 36
    assert body["generationConfig"]["responseMimeType"] == "application/json"
    assert "title" in schema["properties"]
    assert "title" in schema["required"]
    assert "scene_id" not in schema["$defs"]["StoryboardScene"]["properties"]
    assert "required" in schema and "properties" in schema
    assert "JSON Schema" not in body["contents"][0]["parts"][0]["text"]
    assert body["generationConfig"]["maxOutputTokens"] == 2048
    assert body["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "LOW"}


@pytest.mark.parametrize(("duration", "scene_count", "token_limit"), [
    (5, 1, 2048), (15, 3, 2560), (30, 5, 3584), (60, 10, 6144),
])
def test_gemini_duration_scaled_storyboard_planning_is_bounded_and_complete(
        duration, scene_count, token_limit):
    log = []
    scene_duration = duration / scene_count
    board = {"title": "Continuity test", "concept": "A short arc", "video_type": "cinematic",
             "language": "English", "target_duration_seconds": duration,
             "character_sheet": "A person in a blue jacket, same appearance in each shot.",
             "scenes": [{"scene_number": n, "scene_type": "cinematic",
                         "duration_seconds": scene_duration,
                         "visual_prompt": f"Same person continues the action in shot {n}.",
                         "camera_framing": "Medium shot, eye-level",
                         "character_action": "Turns, gestures toward the horizon.",
                         "facial_expression": "Quiet determination",
                         "voiceover_text": f"The story continues in scene {n}."}
                        for n in range(1, scene_count + 1)]}

    provider = GeminiLLM(
        SETTINGS.model_copy(update={"gemini_model": "gemini-3.8-flash"}),
        transport(lambda _: httpx.Response(200, json={
            "candidates": [{"finishReason": "STOP", "content": {"parts": [
                {"text": json.dumps(board)}]}}]}), log))
    brief = {**GEMINI_BRIEF, "target_duration_seconds": duration}

    result = provider.generate_storyboard(brief)

    request = json.loads(log[0].content)
    config = request["generationConfig"]
    prompt = request["contents"][0]["parts"][0]["text"]
    assert len(result.scenes) == scene_count
    assert sum(scene.duration_seconds for scene in result.scenes) == duration
    assert config["maxOutputTokens"] == token_limit
    assert config["thinkingConfig"] == {"thinkingLevel": "LOW"}
    assert f'"preferred_scene_count":{scene_count}' in prompt
    system = request["systemInstruction"]["parts"][0]["text"]
    for quality_instruction in ("chronological continuity", "character_action", "facial_expression",
                                "camera_framing", "dialogue"):
        assert quality_instruction in system


def test_gemini_schema_builder_preserves_property_names_and_checks_every_required_field():
    from app.schemas.storyboard import Storyboard

    schema = GeminiLLM._response_schema(Storyboard.model_json_schema())
    assert "title" in schema["properties"] and "title" in schema["required"]
    assert "scene_number" in schema["$defs"]["StoryboardScene"]["properties"]
    assert set(schema["$defs"]["StoryboardScene"]["required"]).issubset(
        schema["$defs"]["StoryboardScene"]["properties"])
    with pytest.raises(AppError, match="schema is invalid") as error:
        GeminiLLM._response_schema({"type": "object", "properties": {}, "required": ["title"]})
    assert error.value.details["missing_properties"] == ["title"]


def test_gemini_exact_top_level_title_schema_400_fails_once_with_provider_diagnostic():
    log = []
    provider = GeminiLLM(
        SETTINGS.model_copy(update={"max_provider_retries": 2}),
        transport(lambda _: httpx.Response(400, json={"error": {
            "message": "schema at top-level requires unspecified property 'title'"}}), log))
    with pytest.raises(AppError) as error:
        provider.generate_storyboard(GEMINI_BRIEF)
    assert len(log) == 1
    assert error.value.details["http_status"] == 400
    assert error.value.details["retry_attempts"] == 0
    assert "requires unspecified property 'title'" in error.value.message


@pytest.mark.parametrize(("reply", "reason"), [
    ({"candidates": [{"finishReason": "STOP", "content": {"parts": []}}]}, "empty_content"),
    ({"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "{"}]}}]}, "invalid_json"),
    ({"candidates": [{"finishReason": "MAX_TOKENS", "content": {"parts": [{"text": "{\"scenes\":"}]}}]},
     "output_truncated"),
    ({"promptFeedback": {"blockReason": "SAFETY"}}, "safety_blocked"),
])
def test_gemini_response_failures_are_explicit_and_do_not_leak_content(reply, reason):
    log = []
    provider = GeminiLLM(SETTINGS, transport(lambda _: httpx.Response(200, json=reply), log))
    with pytest.raises(AppError) as error:
        provider.generate_storyboard({**GEMINI_BRIEF, "prompt": "private brief marker"})
    assert error.value.details["gemini_diagnostics"]["reason"] == reason
    assert len(log) == 1
    assert "private brief marker" not in json.dumps(error.value.details)


def test_gemini_http_200_invalid_storyboard_has_meaningful_root_issue_and_no_retry():
    reply = gemini_reply()
    reply["candidates"][0]["content"]["parts"][0]["text"] = json.dumps({
        "title": "A test", "video_type": "cinematic", "language": "English",
        "target_duration_seconds": 4,
        "scenes": [{"scene_number": 1, "scene_type": "presenter", "duration_seconds": 4,
                    "visual_prompt": "A person speaks", "voiceover_text": "Hello."}],
    })
    log = []
    provider = GeminiLLM(SETTINGS.model_copy(update={"max_provider_retries": 2}),
                         transport(lambda _: httpx.Response(200, json=reply), log))
    with pytest.raises(AppError) as error:
        provider.generate_storyboard(GEMINI_BRIEF)
    assert len(log) == 1
    assert error.value.details["fields"] == ["$"]
    assert error.value.details["validation_issues"][0]["message"]


def test_gemini_missing_required_fields_identifies_field():
    reply = {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": json.dumps({
        "video_type": "cinematic", "language": "English", "target_duration_seconds": 4,
        "scenes": [{"scene_type": "cinematic", "duration_seconds": 4,
                    "visual_prompt": "A quiet sunrise"}],
    })}]}}]}
    provider = GeminiLLM(SETTINGS, transport(lambda _: httpx.Response(200, json=reply), []))
    with pytest.raises(AppError) as error:
        provider.generate_storyboard(GEMINI_BRIEF)
    assert "title" in error.value.details["fields"]


def test_gemini_validation_preserves_response_shape_diagnostics():
    reply = gemini_reply()
    reply["candidates"][0]["content"]["parts"][0]["text"] = json.dumps({"title": "incomplete"})
    provider = GeminiLLM(SETTINGS, transport(lambda _: httpx.Response(200, json=reply), []))
    with pytest.raises(AppError) as error:
        provider.generate_storyboard(GEMINI_BRIEF)
    assert error.value.details["gemini_diagnostics"]["candidate_count"] == 1
    assert error.value.details["gemini_diagnostics"]["finish_reason"] == "STOP"
    assert "incomplete" not in json.dumps(error.value.details["gemini_diagnostics"])


def test_gemini_recovers_from_transient_503():
    log, sleeps = [], []
    responses = [
        httpx.Response(503, json={"error": {"message": "temporarily unavailable"}}),
        httpx.Response(200, json=gemini_reply()),
    ]
    provider = GeminiLLM(
        SETTINGS.model_copy(update={"max_provider_retries": 2}),
        transport(lambda _: responses.pop(0), log),
    )
    provider.http.sleep = sleeps.append
    provider.http.random_source = lambda: 0.5

    board = provider.generate_storyboard(GEMINI_BRIEF)

    assert board.title == "A test"
    assert len(log) == 2 and sleeps == [0.5]
    assert log[0].url.path.endswith("/models/g:generateContent")


def test_gemini_repeated_503_fails_after_bounded_retries():
    log, sleeps = [], []
    provider = GeminiLLM(
        SETTINGS.model_copy(update={"max_provider_retries": 2}),
        transport(lambda _: httpx.Response(
            503, headers={"x-goog-request-id": "google-request-503"},
            json={"error": {"message": "temporarily unavailable"}}), log),
    )
    provider.http.sleep = sleeps.append
    provider.http.random_source = lambda: 0.5

    with pytest.raises(AppError) as error:
        provider.generate_storyboard(GEMINI_BRIEF)

    assert len(log) == 3 and sleeps == [0.5, 1.0]
    assert error.value.code == "PROVIDER_UNAVAILABLE"
    assert error.value.retryable is True
    assert error.value.details["retry_attempts"] == 2
    assert error.value.details["retry_status"] == "exhausted"
    assert "temporarily unavailable" in error.value.message
    final_attempt = error.value.details["attempt_diagnostics"][-1]
    assert final_attempt["response_metadata"]["headers"]["x-goog-request-id"] == "google-request-503"


@pytest.mark.parametrize(("timeout_type", "expected_calls", "retryable"), [
    (httpx.ConnectTimeout, 3, True), (httpx.ReadTimeout, 1, False),
    (httpx.WriteTimeout, 1, False), (httpx.PoolTimeout, 3, True),
])
def test_gemini_timeout_diagnostics_capture_each_timeout_type(timeout_type, expected_calls, retryable):
    log = []

    def handler(request):
        log.append(request)
        raise timeout_type("simulated timeout", request=request)

    provider = GeminiLLM(
        SETTINGS.model_copy(update={"max_provider_retries": 2}),
        transport(handler, []),
    )
    provider.http.sleep = lambda _: None

    with pytest.raises(AppError) as error:
        provider.generate_storyboard(GEMINI_BRIEF)

    details = error.value.details
    attempts = details["attempt_diagnostics"]
    assert error.value.code == "PROVIDER_TIMEOUT"
    assert details["timeout_type"] == timeout_type.__name__
    assert details["http_status"] is None
    assert details["retry_attempts"] == expected_calls - 1
    assert error.value.retryable is retryable
    assert len(log) == len(attempts) == expected_calls
    if timeout_type in (httpx.ReadTimeout, httpx.WriteTimeout):
        assert details["outcome_uncertain"] is True
        assert details["retry_status"] == "outcome_uncertain"
    else:
        assert details["retry_status"] == "exhausted"
    assert len({attempt["correlation_id"] for attempt in attempts}) == 1
    assert all(attempt["timeout_type"] == timeout_type.__name__ for attempt in attempts)
    assert all(attempt["duration_ms"] >= 0 for attempt in attempts)
    assert details["attempt_duration_ms"] == attempts[-1]["duration_ms"]
    assert details["response_metadata"] == {}
    assert details["correlation_id"] in error.value.message


def test_gemini_honors_retry_after_for_rate_limits():
    log, sleeps = [], []
    responses = [
        httpx.Response(429, headers={"Retry-After": "3"},
                       json={"error": {"message": "rate limit exceeded"}}),
        httpx.Response(200, json=gemini_reply()),
    ]
    provider = GeminiLLM(
        SETTINGS.model_copy(update={"max_provider_retries": 2}),
        transport(lambda _: responses.pop(0), log),
    )
    provider.http.sleep = sleeps.append
    provider.http.random_source = lambda: 0.5

    assert provider.generate_storyboard(GEMINI_BRIEF).title == "A test"
    assert len(log) == 2 and sleeps == [3.0]


@pytest.mark.parametrize(("status", "code", "message"), [
    (401, "INVALID_API_KEY", "API key is invalid"),
    (404, "PROVIDER_REQUEST_REJECTED", "model not found"),
])
def test_gemini_does_not_retry_permanent_errors(status, code, message):
    log = []
    provider = GeminiLLM(
        SETTINGS.model_copy(update={"max_provider_retries": 2}),
        transport(lambda _: httpx.Response(status, json={"error": {"message": message}}), log),
    )

    with pytest.raises(AppError) as error:
        provider.generate_storyboard(GEMINI_BRIEF)

    assert len(log) == 1
    assert error.value.code == code
    assert error.value.details["retry_attempts"] == 0
    assert message in error.value.message


@pytest.mark.parametrize("status,body,code", [
    (401, "", "INVALID_API_KEY"), (402, "", "INSUFFICIENT_CREDITS"), (429, "", "RATE_LIMITED"),
    (429, "quota_exceeded", "QUOTA_EXHAUSTED"), (500, "", "PROVIDER_UNAVAILABLE"),
    (422, "", "PROVIDER_REQUEST_REJECTED")])
def test_error_classification(status, body, code):
    client = ProviderHTTP("x", "https://x.test", {}, 1, 0,
                          transport(lambda r: httpx.Response(status, text=body), []))
    with pytest.raises(AppError) as error:
        client.request("GET", "/")
    assert error.value.code == code


@pytest.mark.parametrize("method,status,calls", [("GET", 500, 3), ("POST", 500, 1), ("POST", 429, 3),
                                                 ("POST", 402, 1),
                                                 ("GET", 401, 1)])
def test_retry_policy_is_bounded_and_safe(method, status, calls):
    log = []
    client = ProviderHTTP("x", "https://x.test", {}, 1, 2,
                          transport(lambda r: httpx.Response(status), log), sleep=lambda s: None)
    with pytest.raises(AppError):
        client.request(method, "/")
    assert len(log) == calls


def test_download_enforces_size_and_checks_redirects(tmp_path):
    checked = []
    def handler(r):
        if r.url.path == "/a":
            return httpx.Response(302, headers={"location": "https://other.test/b"})
        return httpx.Response(200, content=b"x" * 10)
    download("https://one.test/a", tmp_path / "f", 100, transport=httpx.MockTransport(handler),
             check_url=checked.append)
    assert checked == ["https://one.test/a", "https://other.test/b"]
    with pytest.raises(AppError):
        download("https://one.test/b", tmp_path / "g", 5, transport=httpx.MockTransport(handler),
                 check_url=checked.append)


def test_expired_download_url_is_not_retried(tmp_path):
    with pytest.raises(AppError) as error:
        download("https://cdn.test/expired", tmp_path / "expired.mp4", 100,
                 transport=httpx.MockTransport(lambda r: httpx.Response(403)),
                 check_url=lambda _: None)
    assert error.value.code == "DOWNLOAD_FAILED"
    assert error.value.retryable is False
