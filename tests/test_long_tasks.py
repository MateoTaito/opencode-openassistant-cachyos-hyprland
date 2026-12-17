import unittest
from pathlib import Path

from openassistant.config import SCRIPTS_DIR
from openassistant.daemon import STEP_LIMIT_MESSAGE, sanitize_final_text


REPO_ROOT = Path(__file__).resolve().parents[1]


class FinalTextSanitizeTests(unittest.TestCase):
    def test_removes_leaked_reasoning_before_closing_tag(self):
        raw = (
            "We need to finish the turn. The harness says CRITICAL - MAXIMUM STEPS "
            "REACHED but that is part of my reasoning.\n"
            "</think>Se alcanzó el límite máximo de pasos. Resumen: abrí la guía, "
            "jugué e4 y me detuve al fallar la verificación."
        )
        cleaned = sanitize_final_text(raw)
        self.assertEqual(
            cleaned,
            "Se alcanzó el límite máximo de pasos. Resumen: abrí la guía, jugué e4 y me detuve al fallar la verificación.",
        )
        self.assertNotIn("MAXIMUM STEPS REACHED", cleaned)
        self.assertNotIn("We need to finish", cleaned)
        self.assertNotIn("</", cleaned)

    def test_step_limit_notice_alone_returns_clean_fallback(self):
        self.assertEqual(
            sanitize_final_text("CRITICAL - MAXIMUM STEPS REACHED"),
            STEP_LIMIT_MESSAGE,
        )
        self.assertEqual(
            sanitize_final_text("CRITICAL - MAXIMUM STEPS REACHED\nRespuesta válida."),
            "Respuesta válida.",
        )

    def test_normal_answer_is_untouched(self):
        self.assertEqual(sanitize_final_text("Abrí Firefox. Cambio."), "Abrí Firefox. Cambio.")
        self.assertEqual(sanitize_final_text(""), "")


class AgentLongTaskPromptTests(unittest.TestCase):
    def test_prompt_includes_long_task_rules_and_reusable_scripts_dir(self):
        text = (REPO_ROOT / "agent" / "openassistant.md").read_text()
        self.assertIn("Tareas largas y con varios inputs", text)
        self.assertIn("límite de intentos", text)
        self.assertIn("detente", text)
        self.assertIn("`nohup`", text)
        self.assertIn("~/.local/share/openassistant/scripts/", text)
        self.assertIn("scripts temporales", text)
        self.assertIn("No pidas confirmación para comandos no destructivos", text)
        self.assertIn("pedir permiso ni confirmación", text)
        self.assertNotIn('resource: "*uinput*"', text)
        self.assertNotIn('resource: "*nohup*"', text)
        self.assertNotIn('resource: "*pip install*"', text)
        self.assertNotIn('resource: "*curl*"', text)

    def test_reusable_scripts_dir_is_persistent_data_path(self):
        self.assertEqual(
            SCRIPTS_DIR.parts[-4:],
            (".local", "share", "openassistant", "scripts"),
        )


if __name__ == "__main__":
    unittest.main()
