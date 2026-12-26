# Ultimate Funnel AI - Core File Updates

Skill folder `86-ultimate-funnel-ai`, display name Ultimate Funnel AI, version 1.0.17.

This file is the single pointer contract for installing the skill. It adds one
pointer to `TOOLS.md`, at most one optional pointer to `AGENTS.md`, and nothing to
`MEMORY.md`, `SOUL.md`, `IDENTITY.md` or `USER.md`. It contains no installation
receipt and no learning entry.

Whole-file budgets: AGENTS.md 15,000 characters, MEMORY.md 8,000, TOOLS.md 15,000.
Add the pointer in place: update an existing relevant skill index line if one
reaches this skill, otherwise add the block once. Never append a second copy.

## TOOLS.md - UPDATE REQUIRED

On a Mac, the pointer names `$HOME/.openclaw/skills/86-ultimate-funnel-ai/SKILL.md`.
On a server box, it names `/data/.openclaw/skills/86-ultimate-funnel-ai/SKILL.md`.
Resolve WHERE on the box before writing and confirm the file exists.

```markdown
<!-- BEGIN skill:86-ultimate-funnel-ai:pointer -->
For an ad-to-outcome campaign request (matching ads to pages, knowing which ads brought people who showed up or booked, improving ad-to-booking results), read the Ultimate Funnel AI skill first: `$HOME/.openclaw/skills/86-ultimate-funnel-ai/SKILL.md` on a Mac or `/data/.openclaw/skills/86-ultimate-funnel-ai/SKILL.md` on a server box. A request for ads alone stays with Skill 48, a focused page with Skill 71, a multi-step funnel with Skill 49, and a seasonal sale launch with Skill 83.
<!-- END skill:86-ultimate-funnel-ai:pointer -->
```

- WHAT: the Ultimate Funnel AI campaign skill (Skill 86).
- WHERE: the installed `SKILL.md`, resolved on the box.
- WHEN: an ad-to-result campaign request, or a request for the campaign record,
  matched pages, split tests, outcome counts or the weekly campaign report.

## AGENTS.md - OPTIONAL

Add only when this box selects skills from AGENTS.md and no existing skill index line
there already reaches `86-ultimate-funnel-ai`. Same in-place rule and never a second
copy beside the TOOLS.md pointer.

```markdown
<!-- BEGIN skill:86-ultimate-funnel-ai:agents-pointer -->
For ads matched to pages and measured to a business result, read the Ultimate Funnel AI skill: `$HOME/.openclaw/skills/86-ultimate-funnel-ai/SKILL.md`.
<!-- END skill:86-ultimate-funnel-ai:agents-pointer -->
```

## MEMORY.md - NO UPDATE

Deliberately empty. No installation receipt, no version line and no learning entry.
Installation history lives in `CHANGELOG.md` and `skill-version.txt` inside this skill
folder, outside bootstrap.

## SOUL.md - NO UPDATE

No change.

## IDENTITY.md - NO UPDATE

No change.

## USER.md - NO UPDATE

No change.
