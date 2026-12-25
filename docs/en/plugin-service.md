# Plugin recall service

An experimental, separately authorized [private-chat organizer](../organize-service.md) can group eligible hits before automatic injection. A read grant alone cannot publish or undo groups.

Since 2.17.0, LivingMemory has exposed `memory-recall` on AstrBot 4.30.4 and later through [in-process services](https://docs.astrbot.app/dev/star/guides/plugin-services.html). No HTTP listener is required. Older hosts retain existing memory features.

## Administrator setup

Open Diagnostics → Plugins & API. Issue one grant per trusted consumer and save its one-time token in that plugin’s private configuration. No access is granted by default. Anyone holding the token can use it within its scope. The label is informational. Only install trusted plugins in the same process. Revoke grants on the same page.

| Mode | Use | Required fields |
| --- | --- | --- |
| Plugin · Live read | Handle an active message | Name, optional persona allowlist. AstrBot provides the conversation and speaker |
| Plugin · Scheduled read | Independent background job | Name, one exact UMO such as `qq:FriendMessage:12345` and one actual persona ID |

![Plugin grants](/images/plugin-grants-en.png)

HTTP keys and plugin grants are separate. The authenticated dashboard endpoint `POST /page/external/keys` accepts `plugin` or `background` as `mode`. The latter takes exactly one entry each in `allowed_scopes` and `allowed_personas`. Both grant types use `plugin:read`. Last use is recorded with minute granularity.

## Consumer example

Omit `origin` during live message handling. Supply the bound UMO for a scheduled job. Use serializable arguments only. See the [type stub](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/tree/master/contract/memory-recall).

```python
from astrbot.api.star import ServiceUnavailableError


async def read_memories(ctx, grant, query, *, origin=None):
    try:
        memory = await ctx.service.require(
            "lxfight/astrbot_plugin_livingmemory", "memory-recall", timeout=0
        )
        if origin is not None:
            return await memory.recent(grant=grant, origin=origin, limit=10)
        return await memory.search(query, grant=grant, limit=5)
    except ServiceUnavailableError:
        return []
```

`recent` returns the 10 newest items by default without model calls. `search` defaults to 5 hits using lexical and vector retrieval. It may call the embedding model and skips external reranking and chronological fillers. Both accept `limit` from 1 to 20 and leave memory reinforcement unchanged.

```json
[{"id": 42, "text": "Oat latte", "score": null, "metadata": {"create_time": 1797000000, "importance": 0.7}}]
```

`id` is an integer document ID. `create_time` is in Unix seconds. `score` is `null` for recent items. Empty results return `[]`. Invalid parameters raise `ValueError`. Revoked grants, quota exhaustion and scope mismatches raise `PermissionError`. The example handles `ServiceUnavailableError` for optional integrations during startup and reload. Acquire a fresh handle on the next call.

## Recheck references by ID

Before displaying previously referenced memories, call `await memory.resolve([42, 17], grant=grant, origin=origin)`. Supply a list of 1 to 20 distinct positive document IDs up to `2**63 - 1`. Omit `origin` for a live message. Results follow request order with a null score. No embedding call is needed.

Each call checks current access. Missing and invisible items are both omitted. Match by returned ID, never by position, and suppress cached text for omitted items. An ID does not identify a revision. Compare the current text before reusing a specific excerpt. This lookup can reach older eligible documents beyond the 20 most recent items.

## Access boundaries

Live and scheduled grants are distinct. Both obey current allowlists, blacklists, persona and scope rules. Even in shared pools, only active public content from the same origin is eligible. Private, archived, superseded, consolidated and deduplicated records and expired facts are excluded. An unresolved persona prevents access. In user scope, jobs without a speaker can only read enabled shared group channels. Raw transcripts, profiles, writing and deletion are unavailable.

Origin filters apply before candidate ranking and limits. Reloading the plugin stops in-flight reads with `ServiceUnavailableError`. Acquire a new handle on the next request.
