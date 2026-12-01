"""QA не должен автоматически одобрять пустой или неизвестный вердикт."""

from app.orchestrator import _qa_decision


def main() -> None:
    assert _qa_decision({"verdict": "approve", "notes": "проверено"}) == ("approve", "проверено")
    assert _qa_decision({"verdict": " revise ", "notes": "есть ошибка"}) == ("revise", "есть ошибка")

    for invalid in ({}, {"notes": "текст без вердикта"}, {"verdict": "maybe"},
                    {"verdict": "approved"}, {"verdict": None}):
        verdict, reason = _qa_decision(invalid)
        assert verdict is None, (invalid, verdict)
        assert reason, (invalid, reason)

    print("qa guard: только явные approve/revise допустимы; пустые и неизвестные ответы отклоняются — OK")


if __name__ == "__main__":
    main()
