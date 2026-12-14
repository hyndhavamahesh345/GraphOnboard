# DevOnboard 5-Developer Usability Study Protocol (Task 4)

> [!NOTE]
> This protocol defines a repeatable empirical study for **5 developers** who have not previously worked with `pallets/click`. No participant sessions have been executed yet.

## 1. Study Design
- **Participants**: 5 software engineers unfamiliar with `pallets/click` internals.
- **Setup**:
  - **Treatment (DevOnboard)**: Pre-indexed `pallets/click` (`656c391b60c93f2cb052967f7e9c66a8d678900d`) with Graphify graph, 8 onboarding modules, and Graph-aware AI chat (requires live LLM + embedding provider).
  - **Baseline (Normal IDE Workflow)**: Local checkout of `pallets/click` at the same commit SHA in the participant's standard editor/IDE without DevOnboard.
  - Use a counterbalanced crossover (2–3 tasks with DevOnboard, 2–3 tasks with IDE) or a 3-treatment / 2-baseline split, recording exact task order to control for learning effects.

## 2. Standardized Tasks (Per Participant)
1. **Task A — Architecture Understanding** (max 10 min):
   - *Prompt*: "Identify Click's core execution classes, how decorators relate to them, and where CLI output/type conversion live."
   - *Ground Truth*: `src/click/core.py` (`Command`, `Group`, `Context`, `Parameter`, `Option`, `Argument`), `src/click/decorators.py`, `src/click/types.py`, `src/click/utils.py`.
2. **Task B — Feature Location** (max 10 min):
   - *Prompt*: "Locate where `Context` is constructed and how `pass_context` delivers it to a callback."
   - *Ground Truth*: `Command.make_context` / `Context` in `src/click/core.py`, `pass_context` in `src/click/decorators.py`.
3. **Task C — Test Discovery** (max 10 min):
   - *Prompt*: "Identify the exact pytest files to run after modifying `Option` default handling."
   - *Ground Truth*: `tests/test_options.py`, `tests/test_defaults.py`, `tests/test_basic.py`.
4. **Task D — Small Coding Task** (max 20 min):
   - *Prompt*: "Add a validated custom `ParamType` or option behavior in a branch and make the relevant unit tests pass."

## 3. Metrics Recorded Per Participant

| Metric | Definition / Unit | Recording Method |
| :--- | :--- | :--- |
| Time to understand architecture | Seconds from start to accurate summary of core modules | Stopwatch + screen recording |
| Time to locate a feature | Seconds to identify exact file + function/class | Stopwatch |
| Time to identify relevant tests | Seconds to list target `tests/test_*.py` files | Stopwatch |
| Time to complete small coding task | Seconds until `pytest` passes on modified test | Stopwatch + test exit code |
| Accuracy of understanding | Rubric score (`0–4`: files, symbols, call flow, edge confidence) | Grader rubric against ground truth |
| Usefulness feedback | 1–5 Likert scale + open-ended friction points | Post-task survey |

## 4. Reporting Rules
- Report individual participant times, medians/ranges, and exact error counts.
- Do **not** claim statistical significance from `n = 5`.
- Separate observed participant confusion from researcher hypotheses.
