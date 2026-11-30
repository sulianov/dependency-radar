# Weekly status: rules decide, the model narrates, humans own the call

```bash
python -m radar.status --week 4              # Claude if credentials are found, else the template
python -m radar.status --week 4 --no-model   # template only
python -m radar.eval                         # 10 scenarios, three checks
```

Credentials: `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, or an `ant auth login`
profile, whichever the SDK finds first. With none, the template writes the
status. Model: `claude-sonnet-5-5` (override with `RADAR_MODEL` or `--model`).

Output goes to `out/status_weekN.md` and `.json` (the JSON keeps the model's
input, its drafts' validator errors, and the final text).
[Sample (template)](samples/status_week4_template.md).

## Who does what

| Decided in code (rules) | Written by the model |
| --- | --- |
| What is a risk, its severity, its rank | One sentence per top risk: what's wrong |
| Which three risks lead; which other High risks must be named | One concrete ask per risk |
| Who decides (lead of the squad that owns the root issue; both leads for a cycle) | The headline |
| Program Red / Amber / Green, forecast, target, slack | Three lines per program |

Late starts behind an already-flagged issue are grouped under it, so the
model gets "DATA-377 stalled, 4 items waiting", not five separate risks.

## What the model sees

`status.build_input` is the only thing sent: ranked risk groups (rule, reason,
keys, warning days, a few facts like due dates and quiet days), the week's
diff, and program metadata. No ticket summaries or descriptions. A test
checks that no issue summary appears in the request.

The reply comes back as a call to a strict `write_status` tool, so it is
structured, not free text to parse. Current models reject forced tool choice,
so the request uses `tool_choice: auto` and the prompt asks for the tool; a
reply without the call counts as a failed attempt. Effort is `medium` (the
model narrates a fixed input; the rules did the thinking). A safety refusal
goes to Anthropic's default fallback model server-side (`fallbacks: "default"`),
and the validator checks that draft the same way; the status records which
model served it.

## What the validator rejects

`radar/validate.py`, on every draft:

- any issue key, date, number, squad or person not in the input
- a top risk whose sentence doesn't cite one of its own issue keys
- a High risk left out (top three or the "also high" line)
- softening a High risk: "minor", "on track", "manageable", "amber", "green", ...
- digest over 150 words, headline over 25, a program line over 30
- wrong shape: risks out of order, a program missing, not exactly 3 lines

A rejected draft goes back to the model once with the list of errors. If the
second draft also fails, or the API call fails, the template writes the
status. The template runs through the same validator; if it ever failed,
that's a bug and the run stops.

## Eval

`python -m radar.eval` runs 10 fixed scenarios (seed 42 weeks 1-4, plus seeds
1, 2, 3 in weeks 2-4) and checks:

- (a) rules catch every planted problem live that week, and flag nothing else
- (b) the digest mentions every High risk
- (c) zero invented issue keys in what ships

It also counts model drafts the validator rejected and why. Template-only
baseline: 70/70 planted problems, 0 unexpected flags, 30/30 High risks
mentioned, 0 invented keys, longest digest 120 words.

## The stance, in one paragraph

LLMs are good at turning a pile of flags into three asks a VP can act on.
They are bad at judging risk, and they tend to smooth red into amber. So the
model never gets the decision: rules rank and grade the risks and pick who
decides, the model writes the sentences, and a validator refuses anything it
can't trace back to the input. If the model is down or wrong, the status
still goes out.
