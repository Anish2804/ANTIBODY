# Extending the assistant

A bundle names one version of every component. To change a component, add a version; never edit one
that a recorded answer used, because old incidents are replayed against it.

This example adds a deadline rule in which weeks count five working days. It takes three edits.

**1. Write the rule** in `src/antibody/assistant/tools.py` and register it:

```python
def deadline_v3(start: date, value: int, unit: str) -> date:
    """A week is five working days."""
    if unit == "weeks":
        return deadline_v2(start, value * 5, "business_days")
    return deadline_v2(start, value, unit)


TOOLS = {"deadline_v1": deadline_v1, "deadline_v2": deadline_v2, "deadline_v3": deadline_v3}
```

**2. Let a bundle name it** in `src/antibody/domain/manifest.py`:

```python
    tool: Literal["deadline_v1", "deadline_v2", "deadline_v3"]
```

The digest covers the field's value, so every existing bundle keeps its digest.

**3. Test it** in `tests/test_assistant.py`, which needs
`from antibody.assistant.tools import TOOLS` among its imports:

```python
def test_a_week_is_five_working_days() -> None:
    friday = date(2026, 6, 5)
    assert TOOLS["deadline_v3"](friday, 1, "weeks") == date(2026, 6, 12)
    assert TOOLS["deadline_v3"](friday, 3, "hours") == TOOLS["deadline_v2"](friday, 3, "hours")
```

Run `make lint test`. The new version is now available but serves nobody. To release it, diagnose an
incident with `{"tool": "deadline_v3"}` as the trusted value, propose that change, have it approved and
send the candidate through the hidden tests and the release stages like any other repair.

## Other extension points

| To add | Change |
|---|---|
| A prompt, parser or retriever version | The matching function in `assistant/pipeline.py`, its `Literal` in `domain/manifest.py` |
| A diagnosis component | The bundle field and the swap order in `services/triage.py` |
| A gate rule | A field in `Evidence` and a check in `domain/gates.py`, with a row in the parametrized gate test |
| A background job | A handler in `services/investigation.py` that returns its result and a commit function |
| A role or permission | `PERMISSIONS` in `domain/access.py`, then `make reference` |
| A record type | The next migration, with `tenant_id` first in every key |
