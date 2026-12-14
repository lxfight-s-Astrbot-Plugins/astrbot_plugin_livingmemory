# Configuration

> [!NOTE]
> The AstrBot plugin config page keeps only **model providers and reply language**; advanced sections such as recall, reflection, graph, atoms, consolidation, backups, index rebuild and access control now live on the dashboard's **Settings** page, grouped for editing. This page remains the reference for every option.

LivingMemory defaults work for most users. The settings you usually need to touch are model providers, recall size, memory isolation, graph retrieval, backup, and cleanup.

> [!NOTE]
> Every numeric config item has a hard allowed range, shown on the dashboard Settings page as a number field with its allowed range, and in the tables below. The plugin validates the whole configuration against its Pydantic model on startup: out-of-range values, wrong types or invalid enums fail startup with an error instead of being clamped or reset to defaults; fix the reported item and restart.

## Recommended profiles

| Scenario | Recommendation |
| --- | --- |
| First-time setup | Configure only `provider_settings.llm_provider_id` and `provider_settings.embedding_provider_id`; keep the rest at defaults |
| Private long-term assistant | Keep persona and session filtering enabled; keep `summary_trigger_rounds` around 8-12 |
| Group companion | Enable `session_manager.enable_full_group_capture` and consider a larger `context_window_size` |
| Low-resource server | Reduce `index_rebuild_settings.embedding_batch_size`, keep `tasks_limit = 1`, and increase request delays |
| Higher recall quality | Keep graph memory and atomization enabled; set `recall_engine.top_k` to 5-8 |
| Cost-sensitive setup | Lower `top_k`, disable recent-context expansion, and increase summary trigger rounds |

## Adapter sharing and existing memories

Select “Adapters sharing memory” (`filtering_settings.shared_adapter_ids`) in the settings access/isolation group. Selected instances share memory candidates; other instances are isolated. Two bots using the same adapter type still have separate instance IDs. An unset field adds no adapter restriction: session and persona settings determine visibility. Saving unrelated settings does not activate the new policy. After configuring the list, newly added instances are isolated until selected.

| Adapter policy | Session isolation | Visibility |
| --- | --- | --- |
| Shared | Enabled | Each complete session ID remains isolated |
| Shared | Disabled | Candidates from the sharing instances |
| Isolated | Enabled | Current instance and session |
| Isolated | Disabled | Multiple sessions of the current instance |

Persona filtering continues to follow its existing setting. The `user` mode retains the original platform/user scope and does not identify different platform user IDs as one person. Source conversations and recent-message buffers remain attached to actual sessions.

For existing memories stored under actual sessions, keep `legacy` mode and disable session filtering to share reads within the adapter list without rewriting old scopes. For example:

```json
{"filtering_settings":{"memory_scope_mode":"legacy","use_session_filtering":false,"use_persona_filtering":true,"shared_adapter_ids":["qq-main","wechat-main"]}}
```

The first startup recovers ownership from source sessions, retained messages and old scopes, then synchronizes metadata in parent documents, atoms, graph entries and the separate graph-vector document database. Ambiguous, mixed or missing provenance remains unassigned; after enabling the list, these records need explicit ownership before adapter recall can include them. In settings, “Memory ownership” assigns unowned records by their old scope or transfers an old instance's records to another instance.

Affected SQLite databases are backed up under the plugin data directory at `backups/adapter_ownership_*` before ownership changes; a failed update rolls back its transaction. Migration retains text, source sessions, personas and document IDs without regenerating embeddings or rebuilding FAISS/FTS. Consolidation and write-time deduplication preserve adapter ownership rather than mixing records from different sources.

Before manually transferring a batch, pause the affected adapters and wait for running summaries to finish, then resume after the transfer. Configured offline adapters remain selectable. Assignment changes ownership, not `session_id`; with session isolation enabled, an old session does not automatically become the new adapter's session.

Management APIs accept an `adapter_id` query parameter to select the configured range; `page/memories?adapter_id=qq-main` still intersects existing session filters. `POST page/adapters/assign` accepts the target `adapter_id`, old `source_adapter_id` and `session_id`: a null source adapter assigns unowned records for that old scope; a specified source transfers that instance's records. The endpoint uses AstrBot Plugin Views authentication.

## User profile

| Setting | Default | Description |
| --- | --- | --- |
| `profile_settings.enabled` | `true` | Enable structured user profiles |
| `profile_settings.max_chars` | `300` | Character budget for the injected profile text, independent of the memory budget |
| `profile_settings.min_confidence` | `0.6` | Minimum confidence for a profile update to apply directly; lower values become pending candidates |
| `profile_settings.history_limit` | `20` | Number of history versions kept per profile |
| `profile_settings.max_pending` | `50` | Maximum pending candidates kept per profile |

In `global` mode, long-term memories remain shared. Profiles use the adapter instance, sender ID and persona. Existing global profiles remain available on the dashboard without automatic injection or migration. If you customized your group summary prompt, include the speaker’s `sender_id` from the message header in each `profile_updates` entry. Unattributed updates are skipped in multi-speaker windows.

During summarization the model may optionally output `profile_updates` in the same summary JSON (sections `basic` / `preferences` / `status` / `task_preferences`): `set` requires evidence and confidence, `append` de-duplicates into preference lists, and `remove` requires evidence. Every applied update writes a history version, and the profile can be viewed, edited, deleted and its pending candidates resolved from the dashboard user-profile page. The profile does not consume recall `top_k` slots but counts toward the injection character budget; disabling `profile_settings.enabled` stops all profile reads and writes.

## Model providers

| Key | Default | Description |
| --- | --- | --- |
| `provider_settings.embedding_provider_id` | empty (not recommended) | Select an enabled embedding model on AstrBot 4.30.4+. On earlier hosts enter its provider ID. An empty value uses the first available model. |
| `provider_settings.llm_provider_id` | empty | Summarizes conversations and evaluates memory importance. Empty means AstrBot's default LLM |
| `provider_settings.llm_stream_mode` | `auto` | How memory processing calls the LLM: `auto` tries non-streaming first and switches to streaming when the provider reports non-stream requests are unsupported; `always` always streams; `never` always uses non-streaming (previous behavior) |
| `provider_settings.llm_fallback_provider_ids` | `[]` | Ordered fallback Provider IDs tried when the primary LLM fails (JSON array). Switches on timeout, rate limit (429), 5xx or authentication failures; parsing/format errors do not switch. Empty disables fallback |
| `provider_settings.llm_call_timeout_seconds` | `60` | Timeout for each provider's single call (seconds, 5-600). A timeout treats that provider as unavailable and switches to the next one |

Try to keep the embedding model stable. If you change it and old memories recall poorly, run `/lmem rebuild-index`.

See [Embedding Models and BGE-M3](/en/guide/embedding-model) for the SiliconFlow free BGE-M3 parameters, locating the Provider ID, and verification steps.

Providers that only accept streaming requests (`stream=true`) are switched to streaming automatically in `auto` mode; set `always` to force streaming. An interrupted stream, timeout, or missing complete response is treated as a failure, so incomplete results are never written to memory.

With fallback providers configured, the primary provider switches to the next fallback ID on timeout, rate limits, 5xx or authentication failures. Within one provider only transient errors are retried once; JSON parsing, validation or request-format errors never switch providers. Fallback calls record the actual provider ID and fallback count, and `/lmem status` shows the fallback count.

## Session management

| Key | Default | Description |
| --- | --- | --- |
| `session_manager.enable_full_group_capture` | `true` | Captures group messages that do not directly mention the bot |
| `session_manager.context_window_size` | `50` | Historical message window used for summarization and context analysis |
| `session_manager.max_messages_per_session` | `1000` | Maximum stored messages for one session |
| `session_manager.cleanup_batch_size` | `50` | Number of old summarized messages cleaned per batch |

For very busy group chats, lower `context_window_size` or disable full group capture.

History above `max_messages_per_session` first discards summarized messages. If insufficient, the oldest unsummarized buffered messages are also removed with a warning; content not yet stored in memory may be lost. Active snapshots commit their cursor by message ID and timestamp so trimming does not skip retained messages.

## Recall and injection

| Key | Default | Description |
| --- | --- | --- |
| `recall_engine.top_k` | `5` | Number of memories automatically recalled each turn |
| `recall_engine.max_k` | `10` | Maximum results returned by active agent recall |
| `recall_engine.importance_weight` | `1.0` | Importance weight in final ranking |
| `recall_engine.min_importance_for_retrieval` | `0.0` | Minimum importance; `0` disables the filter |
| `recall_engine.min_similarity_for_retrieval` | `0.45` | Minimum vector similarity; keyword-only hits remain eligible; `0` disables the filter |
| `recall_engine.recent_memory_count` | `0` | Recent memories used only to fill remaining slots when relevant results are insufficient |
| `recall_engine.recent_memory_max_age_hours` | `72` | Time window for recent-memory slots |
| `recall_engine.memory_type_filter` | `all` | Use `event_only` to exclude known preference-only or relationship-only memories |
| `recall_engine.tokenizer` | `jieba` | Chinese tokenizer: `jieba` word segmentation, or `builtin` (avoids loading the Jieba dictionary for this plugin); run `/lmem rebuild-index` after switching |
| `recall_engine.fallback_to_vector` | `true` | Falls back to vector search if hybrid retrieval fails |
| `recall_engine.embedding_query_prefix` | `""` | Optional query prefix for document and graph retrieval. Preserve trailing spaces. |
| `recall_engine.embedding_doc_prefix` | `""` | Prefix for documents, duplicate comparisons, restored records and index rebuilds. After changing or clearing it run `/lmem rebuild-index full`, then `/lmem rebuild-graph` if enabled. |
| `recall_engine.rerank_enabled` | `false` | Reranks fused candidates by query relevance with a Rerank model |
| `recall_engine.rerank_provider_id` | `""` | Choose a reranker in Dashboard Settings. Changes apply on the next recall when reranking is enabled. Leave blank to skip. |
| `recall_engine.rerank_candidates` | `20` | Fused candidates sent to the Rerank model (2-100); top_k kept after reranking |
| `recall_engine.fusion_mode` | `score` | Fusion strategy: `score` fuses normalized scores, `rrf` keeps the legacy rank fusion |
| `recall_engine.fusion_bm25_weight` | `0.5` | BM25 route weight for `score` fusion (0-1); the vector route gets `1 - value` |
| `recall_engine.recall_candidate_multiplier` | `3` | Per-route candidate count as a multiple of `k` before fusion (1-10) |
| `recall_engine.fusion_agreement_bonus` | `0.25` | Bonus when both routes return a document at similar ranks (0 disables); the Chinese grid preferred 0.4-0.6 but English data is steadier at 0.25 |
| `recall_engine.injection_method` | `extra_user_content` | Memory injection mode (the only supported add-only temporary-part injection) |
| `recall_engine.inject_with_recent_context` | `false` | Expand with recent conversation. Short follow-ups may fill one remaining slot from the same speaker’s previous turn. |
| `recall_engine.search_cache_enabled` | `true` | Enables short-term retrieval caching |
| `recall_engine.private_memory_notice_enabled` | `true` | Appends a "the user has not been told" notice to memories with `visibility=private` and `disclosed=false`; disable to omit it |

`extra_user_content` is the only supported injection mode: memories are appended to the current user message as a `mark_as_temp` temporary part that AstrBot filters out when saving conversation history, so injection never affects the prefix cache and **never touches AstrBot's conversation history**. The plugin no longer rewrites history message formats or writes content into history. The legacy `user_message_before` / `user_message_after` / `fake_tool_call` / `fake_tool_call_deepseek_v4` / `system_prompt` options are all deprecated and automatically fall back to `extra_user_content`.

Memories may carry optional `visibility` (`public` / `private`) and `disclosed` (boolean) metadata in `documents.metadata`; no database migration is needed and rows without these fields behave as `public` / `true`. When `visibility=private` and `disclosed=false`, automatic injection appends a notice stating that this is a private experience the user has not been told about. Edit the `private_memory_injection_notice` prompt to customise the text, or disable it entirely with `recall_engine.private_memory_notice_enabled`.

## Memory isolation

| Key | Default | Description |
| --- | --- | --- |
| `filtering_settings.use_persona_filtering` | `true` | Recall only: filters recall by the current persona; when disabled, recall is shared across personas while reflections still record the real `persona_id` |
| `filtering_settings.memory_scope_mode` | `legacy` | Preserve legacy behavior, or scope by session, user, or globally |
| `filtering_settings.use_session_filtering` | `true` | Controls session filtering only in `legacy` mode |
| `filtering_settings.isolated_sessions` | Empty | Full session IDs that must always remain isolated, one per line |
| `filtering_settings.user_scope_ignore_platform` | `false` | Only in `user` mode: one identity shares memory across adapters, with no platform segment in the scope; recall also matches legacy scopes, so existing memories need no migration |
| `filtering_settings.scope_platform_aliases` | Empty | Only in `user` mode with `user_scope_ignore_platform=false`: one `source platform=target platform` mapping per line (e.g. `cron=aiocqhttp`); only matched platform segments are replaced, unlisted platforms stay as-is, and the identity segment is still resolved by `access_control.identity_aliases` |
| `filtering_settings.group_blacklist` | Empty | Group memory blacklist, picked from recorded groups in the settings page; blocked groups skip capture, reflection and recall |
| `access_control.whitelist_enabled` | `false` | Allow only listed identities to use long-term memory |
| `access_control.allowed_ids` | Empty | User ID, `platform:user ID`, group ID, or full session ID |
| `access_control.identity_aliases` | Empty | One `source identity=canonical name` mapping per line |

`user` shares memory across private and group chats for the same platform user. `global` shares memory across every non-isolated session. `isolated_sessions` always takes precedence. In `legacy` mode with session filtering disabled, configuring any isolated session moves non-isolated writes into the dedicated global scope so they cannot read isolated data. Enabling the allowlist with an empty list denies automatic capture, summarization, recall, and Agent memory tools.

Aliases are matched in this order: `platform:user ID`, user ID, then current username. The mapped display name is applied before summarization. Scope changes affect newly written memories only; existing memories are not migrated or re-embedded automatically.

`user_scope_ignore_platform` takes precedence over `scope_platform_aliases`: when true, the scope has no platform segment and aliases are not applied.

- Only the platform segment is replaced. When a cron target is a group chat, the event identity segment is the group ID (not a member user ID), producing `livingmemory:user:<target platform>:<group ID>`, which never overlaps a member's personal scope.
- The identity segment is still decided by `resolve_event_identity`, resolved against the event's original platform. Use a bare user ID, a username or the `cron:<user ID>` form for identity aliases; writing `aiocqhttp:<user ID>=<name>` never matches cron events, so cron and private-chat scopes stay inconsistent.
- Access control (whitelist/blacklist) still evaluates the event's original platform and is not rewritten by aliases.
- A duplicated source platform keeps the last entry, and mappings are single-hop, not recursive (`cron=aiocqhttp` + `aiocqhttp=telegram` does not move cron to telegram).
- Enabling it affects new writes only; memories already stored under the source platform scope (e.g. `livingmemory:user:cron:<identity>`) are not included in merged recall. To recall them, preview with `/lmem migrate-scope user`, then apply with `/lmem migrate-scope user apply all` (or use the old scope as source).

## Channel memory

| Key | Default | Description |
| --- | --- | --- |
| `channel_memory.enabled` | `false` | Stores group summaries in a shared per-group channel scope so members can recall them; off keeps the previous behavior |
| `channel_memory.min_user_slots` | `1` | Minimum personal/session results kept during merged recall (0-5) |
| `channel_memory.min_channel_slots` | `1` | Minimum channel-scope results kept during merged recall (0-5) |
| `channel_memory.include_archived` | `false` | Archived memories stay excluded by default; enabling relaxes the status filter only for channel-scope results |
| `channel_memory.personal_capture_enabled` | `false` | Generate personal memories from the speaker's own statements in a group |
| `channel_memory.personal_audience` | `source_group` | `source_group` lets the speaker recall memories in the source group and private chats. `user_scope` additionally allows recall in other groups |
| `channel_memory.personal_min_messages` | `20` | Minimum pending statements from one speaker in a source group, from 2 to 120 |
| `channel_memory.personal_calls_per_hour` | `6` | Limit across all groups for additional summary model calls in each UTC hour, from 1 to 60 |

The channel scope is `livingmemory:channel:<platform>:<group id>`, derived from group events. `enabled` is off by default and changes neither writes nor recall while off. When on, group summaries land in the channel pool while personal memories (private summaries and explicit writes) keep their own scopes; automatic group recall searches the current scope and the channel scope together within one `top_k` budget, keeping `min_user_slots` / `min_channel_slots` results when available. Persona, adapter and allowlist isolation still apply, and toggling the feature never migrates existing memories.

Group-derived personal memories require channel memory, full group capture, and user memory scope. Each source uses the adapter, bot account, source group, and authenticated speaker. The first version keeps short self-reported preferences and habits that the model selects verbatim. Messages with quotes, forwards, or media components are skipped by personal capture. Channel summaries continue on their own history.

The normal summary concurrency limit is shared with at most one running personal summary and three waiting. Each personal summary makes one model request. Failures keep their window for a later qualifying message. The hourly budget is stored across reloads. The buffer keeps up to 1,024 sources and 120 statements per source. When a buffer fills, processed statements are reclaimed first, and another qualifying statement can resume pending work.

With `user_scope`, a speaker can recall their group-derived memories in other groups. Group replies may disclose recalled statements. These memories are available through scoped keyword, vector, and atom retrieval in requests with the speaker's identity. The shared graph, automatic consolidation, and profiles keep their existing memory sources.

## Reflection and lifecycle

| Key | Default | Description |
| --- | --- | --- |
| `reflection_engine.summary_trigger_rounds` | `10` | Number of conversation rounds before summarization |
| `reflection_engine.idle_summary_minutes` | `60` | Idle threshold for an early summary. Set to `0` to disable idle triggers |
| `reflection_engine.background_idle_summary_enabled` | `false` | When the idle threshold is reached, summarize pending messages in sessions whose latest message is a completed bot reply |
| `reflection_engine.max_messages_per_segment` | `120` | Maximum messages per summary segment, including uninterrupted same-day chats |
| `reflection_engine.max_segments_per_run` | `10` | Maximum split segments summarized by one trigger; remaining backlog waits for the next trigger |
| `reflection_engine.window_split_by_day` | `true` | Summarizes only the oldest day when a window crosses midnight, so multi-day chats are not merged into one memory |
| `reflection_engine.window_split_gap_minutes` | `180` | Summarizes only the oldest segment when the idle gap between messages exceeds this many minutes; `0` disables gap splitting |
| `reflection_engine.include_source_time_tags` | `true` | Derives source date tags from original message timestamps |
| `reflection_engine.source_retention_importance_threshold` | `0.8` | Retains original messages separately at or above the threshold |
| `importance_decay.decay_rate` | `0.005` | Daily importance decay (0.5% per day by default) |
| `importance_decay.access_decay_window_days` | `30.0` | Time window for access reinforcement |
| `importance_decay.access_decay_max_count` | `10` | Maximum access reinforcement count |
| `importance_decay.protected_importance_threshold` | `0.6` | Memories at or above this importance do not decay |

Lower `summary_trigger_rounds` if you want the bot to remember faster. Raise it if you want fewer LLM calls.

After you enable background idle summaries, completed replies record the conversation origin. With full group capture enabled, a session whose latest message is from a group member becomes eligible after the bot completes a reply. Earlier buffered messages can be included in the same summary window.

Every 30 seconds the scanner checks up to 64 sessions and queues one summary segment at a time. It pauses when reflection is at capacity and resumes where it stopped. After a failed summary, the scanner waits at least five minutes before attempting it again for that session. Background summaries use the existing summary windows, persona resolution, adapter isolation, and access rules. The setting may increase model calls.

Message-driven summaries are triggered by unsummarized rounds. Windows split across days or long idle gaps. The same task summarizes segments oldest-first until it clears the backlog or reaches `max_segments_per_run`. A later trigger handles the remaining backlog. Stored message time prefers the platform message timestamp and falls back to the receipt time when it is missing or implausible (for example millisecond timestamps or a clock clearly ahead), so window boundaries follow when messages actually happened.

Retained source is written only to the SQLite `memory_sources` table, not to vector, BM25, graph, or atom indexes, so it does not increase vector count. It does increase database disk usage. Re-summarizing from Dashboard calls the LLM once, replaces the old memory, and regenerates its embedding and all derived indexes.

Each input contains at most `max_messages_per_segment` messages, with earlier day or idle boundaries taking precedence. A retry uses the retained messages from the original segment. Later messages wait for the next segment. Reaching the retry limit skips only the failed segment. Reflection-triggered consolidation is scheduled after backlog processing, and its persistence shares a lock with reflection while LLM inference remains concurrent.


## Agent tools

| Key | Default | Description |
| --- | --- | --- |
| `agent_tools.enable_recall_tool` | `true` | Registers `recall_long_term_memory` for active recall |
| `agent_tools.enable_memorize_tool` | `false` | Registers `memorize_long_term_memory` for active writes |
| `agent_tools.enable_forget_tool` | `false` | Registers `forget_long_term_memory`; admin-only, archives (soft-deletes) memories reversibly, restorable by an admin from the WebUI |
| `agent_tools.forget_tool_max_memories` | `3` | Maximum memories a single forget call may archive (1-10); larger requests are rejected entirely |
| `agent_tools.forget_tool_cooldown_seconds` | `60` | Minimum interval between successful archives in one session (0-3600); `0` disables the limit |
| `agent_tools.enable_agentic_recall_beta` | `false` | Enables multi-turn agentic recall (beta); requires `enable_recall_tool` |
| `agent_tools.agentic_recall_max_calls` | `3` | Shared recall/evidence tool calls allowed per request (1-20) |
| `agent_tools.agentic_recall_time_budget_seconds` | `20` | Cumulative memory-tool time per request in seconds (1-300) |
| `agent_tools.agentic_recall_max_result_chars` | `6000` | Maximum characters returned by one beta memory-tool call (500-100000); longer output continues via cursors |

The write tool is powerful and depends on model discipline. Start with active recall, then enable active writes after observing stable behavior.

The forget tool is off by default and only applies to admins when enabled: the model can only archive memories (removed from retrieval, documents retained) and never physically deletes them. An admin can filter by `archived` on the Dashboard memory page and set the status back to `active` to restore. Per-call count and per-session cooldown are enforced.

Agentic recall is a beta and off by default. When enabled, `recall_long_term_memory` gains people-centric search, event-time ranges, exclusion of seen candidates and cursored paging, and `read_memory_evidence` is registered to read a memory's active facts and, when the whole source is verifiably visible, its retained text. Tool calls, cumulative tool time and per-call output share one per-request budget. The rule prompt is injected add-only as a temporary part. The switch and the three budget fields are always shown on the settings page; they take effect for new requests after saving and reloading the plugin.

## Graph memory and atomization

| Key | Default | Description |
| --- | --- | --- |
| `graph_memory.enabled` | `true` | Enables graph-route retrieval |
| `graph_memory.document_route_weight` | `0.65` | Document-route weight |
| `graph_memory.graph_route_weight` | `0.35` | Graph-route weight |
| `graph_memory.cross_route_bonus` | `0.08` | Bonus when both routes hit the same memory |
| `graph_memory.expansion_hops` | `1` | Graph neighbor expansion hops |
| `graph_memory.dynamic_route_weighting` | `true` | Adjusts route weights based on query intent |
| `graph_memory.atom_enabled` | `true` | Enables memory atomization |

For relationship-heavy use, increase graph-route weight or set `expansion_hops` to `2`. If the database is large, second-hop expansion adds query cost, so use the WebUI recall debugger to inspect results first.

## Backup, migration, and cleanup

| Key | Default | Description |
| --- | --- | --- |
| `migration_settings.auto_migrate` | `true` | Migrates old databases at startup |
| `migration_settings.create_backup` | `true` | Creates a backup before migration |
| `backup_settings.enabled` | `true` | Daily database backup |
| `backup_settings.keep_days` | `7` | Daily backup retention; version backups keep only the 2 newest and total backup size is capped at 512 MB |
| `forgetting_agent.auto_cleanup_enabled` | `true` | Daily cleanup for old low-importance memories |
| `forgetting_agent.auto_archived_enabled` | `true` | Archives cleanup candidates outside retrieval indexes instead of deleting them |
| `forgetting_agent.cleanup_days_threshold` | `120` | Age threshold for cleanup candidates |
| `forgetting_agent.cleanup_importance_threshold` | `0.25` | Importance threshold for cleanup candidates |

SQLite backups include committed data. For databases of at least 2 GiB with fewer than 5% of pages on the freelist, the plugin copies pages directly to reduce backup time. Other databases use `VACUUM INTO` for compaction when available. Both paths run `PRAGMA quick_check` before replacing the destination file.

Automatic archiving is enabled by default; source documents remain visible and restorable in the Dashboard. Restoring regenerates the embedding and rebuilds BM25, graph, and memory-atom indexes.

## Memory store consolidation

| Key | Default | Description |
| --- | --- | --- |
| `memory_consolidation.enabled` | `false` | Enables periodic memory-store consolidation |
| `memory_consolidation.trigger` | `daily` | Trigger mode: `daily` = daily schedule, `reflection` = piggyback on each reflection |
| `memory_consolidation.granularity` | `session` | Aggregation granularity: `session` = same session, `semantic` = cross-session semantic clustering |
| `memory_consolidation.keep_original` | `archive` | Handling of originals after merge: `archive` = keep archived, `delete` = remove permanently |
| `memory_consolidation.min_memories_per_group` | `3` | Minimum memories per group to trigger consolidation |
| `memory_consolidation.min_age_days` | `7` | Only consolidate memories older than this many days |
| `memory_consolidation.max_importance` | `0.5` | Only consolidate memories below this importance |
| `memory_consolidation.max_groups_per_run` | `5` | Maximum groups consolidated per run |
| `memory_consolidation.semantic_similarity_threshold` | `0.7` | Minimum similarity in semantic clustering mode |

Memory consolidation controls the memory-store size at the source: scattered low-value memories are aggregated, organized, and summarized into a single concise memory, avoiding information loss from hard truncation at injection time. The merged result is written as a new memory and the originals are archived or deleted according to `keep_original`. With `trigger=reflection`, a 6-hour cooldown prevents per-message triggering.

## Database open errors

`unable to open database file` is `SQLITE_CANTOPEN`, which must be investigated separately from `database is locked` / `SQLITE_BUSY` ([#345](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/issues/345)). Failed access-statistics writes now log the main database `db_path`, underlying `sqlite_errorcode`, `sqlite_errorname` and full traceback. Extended error codes are retained when the runtime exposes them.

Use that path to check that the database parent directory is available and writable by the account running AstrBot. Include the diagnostic log and full traceback when reporting the error. Version 2.7.3 already fixed transactions retaining locks after exceptions, cancellation or commit failure; remaining open failures need the actual SQLite error code to identify their cause.

`disk I/O error` maps to `SQLITE_IOERR`: when the data directory lives on a shared filesystem such as a Docker Desktop bind mount or a network share, SQLite cannot use the WAL `-shm` shared-memory index and new connections joining WAL fail. The plugin identifies the mount type and probes WAL at startup, falling back to rollback journal with a log hint when WAL is unavailable; moving the data directory onto a Docker named volume or a local disk restores WAL automatically.

## Index rebuild tuning

| Key | Default | Description |
| --- | --- | --- |
| `index_rebuild_settings.batch_size` | `50` | Memories read per batch |
| `index_rebuild_settings.embedding_batch_size` | `8` | Texts per embedding request |
| `index_rebuild_settings.tasks_limit` | `1` | Embedding concurrency limit |
| `index_rebuild_settings.max_retries` | `5` | Retry count for a failed batch |
| `index_rebuild_settings.request_delay` | `5.0` | Delay between embedding requests |
| `index_rebuild_settings.max_failure_ratio` | `0.02` | Allowed failure ratio |

If you hit API rate limits, increase `request_delay` first, then lower `embedding_batch_size`. Avoid raising concurrency blindly; index rebuilds are more about finishing reliably than finishing aggressively.

## Recall tracing

`trace_settings` records explainable traces for every memory recall: per-route candidate counts and latency, rejection reasons from the retrieval policy, and the final injected memory count and characters. Traces stay in an in-process ring buffer (`max_records`) and are served by `/lmem trace` and the Page API; disk persistence and raw query text are off by default, and only `query_hash` is stored.

| Key | Default | Description |
| --- | --- | --- |
| `trace_settings.enabled` | `true` | Record no trace data at all when disabled |
| `trace_settings.max_records` | `50` | Recent traces kept in memory; `0` disables the buffer |
| `trace_settings.persist_enabled` | `false` | Append daily JSONL files under the plugin data directory |
| `trace_settings.include_query_text` | `false` | Store raw query text; only a hash is stored by default |
| `trace_settings.max_file_mb` | `10` | Per-file size cap; appends stop for the day once reached |
| `trace_settings.retention_days` | `7` | Trace retention days; expired files are pruned on the next write |

With `persist_enabled` on, traces are appended daily under the `recall_traces` directory. The Page API exposes `traces` and `traces/stats` for traces, and the `memories` lineage endpoint returns source messages, supersede chain, graph context and traces that cited the memory.
