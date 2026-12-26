---
type: decision
summary: The engineering standards this repository declines, with the reason for each and when to look again.
created_date: 2026-12-26
updated_date: 2026-12-26
---

# Decisions

This page records which standards of the `constellation` canon this repository does not follow, and why. The owner approved each entry on 2026-12-24. [`canon.toml`](../canon.toml) lists them for the `canon` tool, which asks again when a declined standard changes in a part that concerns this repository.

The adopted standards are in [`docs/standards/`](standards/README.md).

## STD-01 is declined: the plugin has no command for people

STD-01, version 8, governs command lines. Orbit starts this plugin's launcher and exchanges JSON with it. Nobody types its commands. Look again if the plugin gets a command of its own.

## STD-02 is declined for now: the plugin is small

STD-02, version 21, governs architecture and errors. It is written mostly for larger programs in several layers, and this plugin is one small Python package. Look again when someone starts a new feature here.

## STD-06 is declined: Orbit keeps the design

STD-06, version 8, governs design documents. The design of the human decision channel, this plugin's part included, is in [Orbit's repository](https://github.com/constellation-works/orbit/blob/agent-main/docs/design/human-decision-channel/2_design.md). A second set here would drift from it.

## STD-07 is declined: the plugin has no screen

STD-07, version 22, governs screens. The plugin sends plain mail and returns JSON. Orbit's dashboard draws the panel that shows its activity.

## STD-16 is declined: the plugin publishes no releases

STD-16, version 3, governs releases. The plugin is installed from a commit, and has no published package or tag. Look again before a first release.
