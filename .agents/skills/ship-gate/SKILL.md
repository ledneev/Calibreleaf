---
name: ship-gate
description: Set the user-visible goal, scope, demo and review budget before planning or reviewing a BenchPress change.
---

# Ship gate

Purpose: raise the share of work that produces a visible result. Not faster typing, fewer loops.

## 1. Goal line (top of every plan and every report)
- Goal: one sentence, in the user's words, of what they will be able to do or see.
- This change contributes directly: yes/no. If no, label it "detour", give a time box, and ask before starting.

## 2. Demo gate
A step is not done until the user-visible outcome has run once for real (browser opened, endpoint called, screenshot taken). Do the demo before hardening, extra tests, or reviews of defensive code. Report in one line what the user can do now that they could not before.

## 3. Scope before review
Before any review, write three lines: what is protected, who or what is the adversary, what is explicitly out of scope (accepted risks). A finding is MEDIUM or higher only if there is a realistic path under this model. Otherwise it is LOW. LOW and out-of-scope findings get one line in the backlog: no plan, no code.

## 4. Review budget
- At most 2 review rounds per PR. Round 2 reviews only the diff of the fixes.
- The reviewer gets the diff and the three-line scope, not the whole repo. Use the cheapest suitable model unless the PR touches auth, sessions, CSRF, RLS, secrets or uploads.
- No round 3 unless a HIGH exists; then stop and ask the human.

## 5. Fix by deletion first
For each finding ask, in order: can the code that creates it be removed? can the rule be made additive (extra input can only add protection)? Only then add a guard. A fix that adds a new subsystem, a new dependency, or more than ~60 lines needs the human's OK before coding. Fixes are new code and count against the review budget.

## 6. Loop alarm
If the work is a fix for a fix, or the task list has grown by more than 50% since the plan was approved, stop and send: current goal, what is done, what the loop is, two options with their cost. Do not continue silently.

## 7. State clarity
After each commit, and on request, print one screen: branch, commits since main (one line each), uncommitted changes, extra worktrees and directories you created. Remove scratch directories you created before finishing the task.