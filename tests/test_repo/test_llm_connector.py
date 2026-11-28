import json
import unittest
from unittest.mock import MagicMock, patch, mock_open

from lexicon.entities.lexicon_constants import (
    LLM_AUDIO_PROMPT,
    OPENAI_LLM_MODEL,
    OPENAI_AUDIO_VOICE,
)
from lexicon.entities.lexicon_entity_model import AudioConfig, JapaneseVocabRequest
from lexicon.repo.llm_connector import _audio_input, _generate_audio, automatically_generate_definition, write_audio_to_file
from fixtures.lexicon_fixtures import mock_app_config, mock_japanese_vocab_request

class TestLlmConnector(unittest.TestCase):


    @patch("lexicon.repo.llm_connector.urlopen")
    def test_automatically_generate_definition(self, urlopen_mock: MagicMock):
        """
        GIVEN -
        - a populated AppConfig object
        WHEN -
        - automatically_generate_definition is called
        THEN -
        A JapaneseVocabRequest object is returned
        with word_definition populated from an openai api call
        """
        urlopen_mock.return_value.__enter__.return_value.read.return_value = json.dumps({
            "output": [
                {
                    "id": "rs_123",
                    "type": "reasoning",
                    "summary": []
                },
                {
                    "id": "msg_123",
                    "status": "completed",
                    "type": "message",
                    "content": [
                        {
                            "type": "output_text",
                            "text": "sample, definition"
                        }
                    ]
                }
            ]
        }).encode("utf-8")


        api_definition = automatically_generate_definition(
            mock_app_config(),
            mock_japanese_vocab_request(),
        )


        args, kwargs = urlopen_mock.call_args
        payload = json.loads(args[0].data.decode("utf-8"))

        self.assertEqual(
            payload["model"],
            OPENAI_LLM_MODEL
        )
        self.assertIn("concise Japanese definitions", payload["input"])
        self.assertIn("simple Japanese vocabulary", payload["input"])
        self.assertIn("Provide a very concise Japanese definition", payload["input"])
        self.assertIsNotNone(api_definition.word_definition)


    def test_reading_precedence_and_empty_input(self):
        self.assertEqual(_audio_input(mock_japanese_vocab_request()), "れい")
        self.assertEqual(_audio_input(JapaneseVocabRequest(vocab_to_create="ありがとう")), "ありがとう")
        with self.assertRaises(ValueError):
            _audio_input(JapaneseVocabRequest())

    @patch("lexicon.repo.llm_connector.create_connection")
    def test_realtime_audio_and_wav(self, connect):
        import base64
        import tempfile
        import wave
        from pathlib import Path
        pcm = b"\x01\x00" * 240
        connection = connect.return_value
        connection.recv.side_effect = [json.dumps(event) for event in [
            {"type": "session.created"},
            {"type": "session.updated"},
            {"type": "response.output_audio.delta", "delta": base64.b64encode(pcm[:200]).decode()},
            {"type": "response.output_audio.delta", "delta": base64.b64encode(pcm[200:]).decode()},
            {"type": "response.done", "response": {"status": "completed"}},
        ]]
        with tempfile.TemporaryDirectory() as directory:
            write_audio_to_file(mock_app_config(), AudioConfig(file_name="test.wav", full_directory_path_to_write_file=directory), mock_japanese_vocab_request())
            with wave.open(str(Path(directory) / "test.wav"), "rb") as audio:
                self.assertEqual(audio.getframerate(), 24000)
                self.assertEqual(audio.getnchannels(), 1)
                self.assertEqual(audio.getsampwidth(), 2)
                self.assertEqual(audio.readframes(240), pcm)
        events = [json.loads(call.args[0]) for call in connection.send.call_args_list]
        self.assertEqual(events[0]["session"]["audio"]["output"]["voice"], OPENAI_AUDIO_VOICE)
        self.assertEqual(events[1]["item"]["content"][0]["text"], "れい")
        self.assertEqual(events[2]["type"], "response.create")
        connection.close.assert_called_once()

    @patch("lexicon.repo.llm_connector.create_connection")
    def test_failed_or_empty_responses_do_not_overwrite_audio(self, connect):
        import tempfile
        from pathlib import Path
        failures = [
            {"type": "error", "error": {"code": "invalid_request"}},
            {"type": "response.done", "response": {"status": "failed"}},
            {"type": "response.done", "response": {"status": "completed"}},
        ]
        for event in failures:
            with self.subTest(event=event), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "test.wav"
                path.write_bytes(b"existing")
                connect.return_value.recv.side_effect = [json.dumps(event)]
                with self.assertRaises(RuntimeError):
                    write_audio_to_file(mock_app_config(), AudioConfig(file_name="test.wav", full_directory_path_to_write_file=directory), mock_japanese_vocab_request())
                self.assertEqual(path.read_bytes(), b"existing")
                connect.return_value.close.assert_called()

    @patch("lexicon.repo.llm_connector.create_connection")
    def test_timeout_and_disconnect_close_connection(self, connect):
        for failure in [TimeoutError("timeout"), ""]:
            with self.subTest(failure=failure):
                connect.return_value.recv.side_effect = [failure]
                with self.assertRaises((TimeoutError, RuntimeError)):
                    _generate_audio(mock_app_config(), "れい")
                connect.return_value.close.assert_called()
