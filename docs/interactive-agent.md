# Agent input for an owned interactive session

Use this optional route to observe the current scene in an already prepared,
owned SE or VR session. Each input can produce one agent-authored `inspect
scene` action and a linked text or speech reply. The agent interprets the
request. The runner accepts explicit structured actions.

Add these fields to the external game configuration. Use the real agent
binding and distinct source IDs for the chosen text and voice inputs.

```json
{
  "interactive_session": {
    "channelConfig": "D:/TestBench/commands/channel.json",
    "maximumSeconds": 600,
    "sourceId": "operator.actions",
    "allowedTools": ["inspect"],
    "manageCommandEndpoint": true,
    "agentInput": {
      "binding": {"provider": "codex", "conversationId": "EXACT-CHAT", "agentId": "EXACT-AGENT"},
      "textSourceId": "player.text",
      "voiceSourceId": "player.voice"
    }
  }
}
```

Initialize the external channel with `python -m skyrim_autotest.command_bus
--config PATH init`, without a session argument. Start an authorized run via the
normal owner and Polygon workflow. The `interactive-ready` event gives the actual
`agentInput.sessionId`, its fixed agent binding and the separate executor session.
The runner creates the pair once and closes routing when its hold ends.

1. Submit text to the agent input session with `kind` set to `text`, the
   configured text source and a durable, unique `sourceEventId`. For speech,
   start [ASRBridge](voice-v2.md) with the exact input session and configured
   voice source. It forwards final utterances while the agent is busy. Keep
   transcripts, audio and the channel database in private external storage.
2. The agent claims the input with `next` and records `delivered` using the
   exact command ID and claim. After interpreting it, use `route-action`
   with `sessionId`, `commandId`, `claimId`, `binding` and the following
   `action` object. An identical retry returns the same executor action ID.

   ```json
   {"schemaVersion": 1, "operation": "tool", "tool": "inspect", "args": {"kind": "scene"}, "timeoutSeconds": 5}
   ```

3. Use `action-status` with `sessionId`, `commandId` and `binding`. The read
   is accepted after the run-owned DevBench process, endpoint and sampled
   world identify a loaded scene within the action and input deadlines. A
   late native reply can remain in the journal while the action is uncertain.
   `state=completed` with `observed=true` and the returned observation allows
   the agent to report the observed scene.
4. Use `reply-action` with the original claim, `channel` set to `response`
   or `speech`, and the interpreted `text` reply. An external adapter claims
   the matching outbox item, sends or plays the result, and records delivery.
   Its `outbox-complete` result must have `outboxId`, `commandId`, `binding`
   and `receiptRef` from the actual output provider. SQLite checks the
   association. The output adapter establishes actual chat delivery or playback.
   Complete the original agent input with `complete` after handling it.

For command-line calls, use `python -m skyrim_autotest.command_bus --config PATH
OPERATION --json-file ARGUMENTS.json`. The authenticated loopback and stdio MCP
transports expose the same operations. `action-status` lists queued replies and
their provider receipt references separately from the native observation.

The run journal links `interactive-source-bound`, the original `inspect` record
with `interactiveActionId` and `clientRequestId`, and
`interactive-observation-completed`. The close record retains up to 256 linked
actions with output status and any receipt references already recorded, with an
explicit completeness flag. Let the output adapter record its receipt before
finishing if that receipt is required in the run archive. Private human input
and reply text remain in the command channel. The linked path currently covers
scene readback. Extend the action and independent effect contract before using
this path for world changes. See [offline and native acceptance](validation.md)
for evidence scope.
