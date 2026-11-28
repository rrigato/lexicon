import base64
import tempfile
import time
import wave

from websocket import create_connection

import json
import logging
import os
from copy import deepcopy
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from lexicon.entities.lexicon_constants import (
    LLM_AUDIO_PROMPT,
    LLM_SYSTEM_PROMPT,
    OPENAI_AUDIO_API_URL,
    OPENAI_AUDIO_MODEL,
    OPENAI_AUDIO_VOICE,
    OPENAI_API_URL,
    OPENAI_LLM_MODEL,
    OPENAI_LLM_REASONING_EFFORT,
)
from lexicon.entities.lexicon_entity_model import AppConfig, JapaneseVocabRequest, AudioConfig


def _audio_input(request: JapaneseVocabRequest) -> str:
    text = (request.hiragana_text or request.vocab_to_create or "").strip()
    if not text:
        raise ValueError("Audio generation requires Japanese text")
    return text


def _generate_audio(app_config: AppConfig, text: str) -> bytes:
    """Collect one complete Realtime response as mono 24 kHz PCM16."""
    deadline = time.monotonic() + 60
    connection = create_connection(
        f"{OPENAI_AUDIO_API_URL}?model={OPENAI_AUDIO_MODEL}",
        header={"Authorization": f"Bearer {app_config.llm_api_key}"},
        timeout=30,
    )
    chunks = []
    try:
        connection.send(json.dumps({
            "type": "session.update",
            "session": {
                "type": "realtime",
                "output_modalities": ["audio"],
                "instructions": LLM_AUDIO_PROMPT,
                "audio": {
                    "input": {"turn_detection": None},
                    "output": {
                        "format": {"type": "audio/pcm", "rate": 24000},
                        "voice": OPENAI_AUDIO_VOICE,
                    },
                },
            },
        }))
        started = False
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Audio generation timed out")
            connection.settimeout(min(30, remaining))
            raw = connection.recv()
            if not raw:
                raise RuntimeError("Audio connection closed before completion")
            event = json.loads(raw)
            event_type = event.get("type")
            if event_type == "error":
                code = event.get("error", {}).get("code", "unknown")
                raise RuntimeError(f"OpenAI Realtime audio error: {code}")
            if event_type == "session.updated" and not started:
                started = True
                connection.send(json.dumps({
                    "type": "conversation.item.create",
                    "item": {
                        "type": "message", "role": "user",
                        "content": [{"type": "input_text", "text": text}],
                    },
                }))
                connection.send(json.dumps({"type": "response.create"}))
            elif event_type == "response.output_audio.delta":
                chunks.append(base64.b64decode(event["delta"], validate=True))
            elif event_type == "response.done":
                status = event.get("response", {}).get("status")
                if status != "completed":
                    raise RuntimeError(f"Audio generation did not complete: {status}")
                pcm = b"".join(chunks)
                if not pcm or len(pcm) % 2:
                    raise RuntimeError("Audio response contained no valid PCM16 audio")
                return pcm
    finally:
        connection.close()


def _encoded_openapi_post_data(
    system_prompt: str,
    user_prompt: str,
) -> bytes:
    """
    Encodes the OpenAI API post data
    """
    return json.dumps({
        "model": OPENAI_LLM_MODEL,
        "input": f"{system_prompt}: {user_prompt}",
        "reasoning": {"effort": OPENAI_LLM_REASONING_EFFORT},
        "text": {"verbosity": "low"},
    }).encode()

def _openai_api_request_headers(app_config: AppConfig) -> dict:
    """Returns a deepcopy of OpenAI API request headers"""

    return deepcopy({
        "Content-Type": "application/json",
        "Authorization": f"Bearer {app_config.llm_api_key}"
    })

def _parse_openai_response(response_data: dict) -> str:
    """
    Parses the OpenAI API response

    Parameters
    ----------
    response_data : dict
        openai docs for response endpoint:
        https://platform.openai.com/docs/api-reference/responses/create
    """
    response_message = [
        message for message in response_data["output"]
        if message["type"] == "message"
    ]
    return response_message[0]["content"][0]["text"]


def automatically_generate_definition(
    app_config: AppConfig,
    japanese_vocab_request: JapaneseVocabRequest
) -> JapaneseVocabRequest:
    """
    Returns a new JapaneseVocabRequest object where only
    the word_definition is populated from an OpenAI API call
    """
    logging.info(f"automatically_generate_definition - start forming api call")

    user_prompt = (
        "Provide a very concise Japanese definition "
        "using simple Japanese vocabulary "
        "for the Japanese word: "
        f"{japanese_vocab_request.vocab_to_create}"
    )

    request = Request(
        OPENAI_API_URL,
        data=_encoded_openapi_post_data(
            system_prompt=LLM_SYSTEM_PROMPT,
            user_prompt=user_prompt
        ),
        headers=_openai_api_request_headers(app_config),
        method="POST"
    )

    logging.info(f"automatically_generate_definition - user_prompt: \n {user_prompt}")

    try:
        with urlopen(request) as response:
            response_data = json.loads(response.read().decode())
            logging.info(f"automatically_generate_definition - response_data: \n {response_data}")
            word_definition = _parse_openai_response(response_data)

            return JapaneseVocabRequest(
                word_definition=word_definition
            )
    except HTTPError as e:
        error_body = e.read().decode("utf-8", errors="replace")
        logging.error(
            "OpenAI API error status=%s reason=%s body=%s",
            e.code,
            e.reason,
            error_body,
        )
        raise e


def write_audio_to_file(
    app_config: AppConfig,
    audio_config: AudioConfig,
    japanese_vocab_request: JapaneseVocabRequest,
) -> None:
    """Generate speech and atomically save a WAV file for Anki playback."""
    path = os.path.join(
        audio_config.full_directory_path_to_write_file, audio_config.file_name
    )
    if not path.lower().endswith(".wav"):
        raise ValueError("Realtime audio must be saved with a .wav extension")
    pcm = _generate_audio(app_config, _audio_input(japanese_vocab_request))
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(dir=os.path.dirname(path), suffix=".wav", delete=False) as temp:
            temporary_path = temp.name
        with wave.open(temporary_path, "wb") as output:
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(24000)
            output.writeframes(pcm)
        os.replace(temporary_path, path)
    finally:
        if temporary_path and os.path.exists(temporary_path):
            os.unlink(temporary_path)
