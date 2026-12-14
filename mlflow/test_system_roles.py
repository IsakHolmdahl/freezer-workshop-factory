"""Run with the MLflow image and bootstrap on PYTHONPATH; no model calls needed."""

import copy
import subprocess
import sys
import unittest

import litellm
from litellm.llms.github_copilot.chat.transformation import GithubCopilotConfig


class CopilotSystemRoleTests(unittest.TestCase):
    def test_bootstrap_loaded_in_fresh_worker(self):
        subprocess.run(
            [sys.executable, "-c",
             "import litellm; assert litellm.disable_copilot_system_to_assistant is True"],
            check=True,
        )

    def test_adapter_preserves_roles_content_and_tools(self):
        self.assertIs(litellm.disable_copilot_system_to_assistant, True)
        messages = [
            {"role": "system", "content": "Follow the role instructions."},
            {"role": "user", "content": "Redesign the UI"},
            {"role": "assistant", "content": None, "tool_calls": [{
                "id": "dispatch", "type": "function",
                "function": {"name": "bash", "arguments": '{"command":"scion list"}'},
            }]},
            {"role": "tool", "tool_call_id": "dispatch", "content": "[]"},
        ]
        original = copy.deepcopy(messages)
        adapter = GithubCopilotConfig()
        for model in ("claude-sonnet-4", "gemini-2.5-pro"):
            with self.subTest(model=model):
                request = adapter.transform_request(model, messages, {"stream": True}, {}, {})
                self.assertEqual(request["messages"], original)
                self.assertEqual(messages, original)
                self.assertTrue(request["stream"])
                self.assertEqual(request["model"], model)


class ReasoningEffortDefaultTests(unittest.TestCase):
    def test_endpoint_default_applies_only_when_agent_sends_none(self):
        import os
        from unittest import mock

        import sitecustomize

        env = {"MLFLOW_ENDPOINT_MEDIUM": "claude-sonnet-5-5:0.5,gpt-6.1-terra:0.5",
               "MLFLOW_REASONING_EFFORT_MEDIUM": "low", "MLFLOW_REASONING_EFFORT_SMALL": ""}
        with mock.patch.dict(os.environ, env, clear=True):
            efforts = sitecustomize._default_efforts()
        self.assertEqual(efforts, {"claude-sonnet-5-5": "low", "gpt-6.1-terra": "low"})

        adapter = GithubCopilotConfig()
        with mock.patch.object(sitecustomize, "_DEFAULT_EFFORTS", efforts):
            for model in ("claude-sonnet-5-5", "github_copilot/gpt-6.1-terra"):
                with self.subTest(model=model):
                    mapped = adapter.map_openai_params({}, {}, model, False)
                    self.assertEqual(mapped.get("reasoning_effort"), "low")
            mapped = adapter.map_openai_params({"reasoning_effort": "high"}, {}, "claude-sonnet-5-5", False)
            self.assertEqual(mapped["reasoning_effort"], "high")
            self.assertNotIn("reasoning_effort", adapter.map_openai_params({}, {}, "claude-haiku-5-5", False))


if __name__ == "__main__":
    unittest.main()
