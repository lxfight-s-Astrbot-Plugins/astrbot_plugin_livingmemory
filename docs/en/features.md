# Features

LivingMemory turns conversations into searchable memories. Manage them in the [dashboard](/en/webui) and use recall traces to see which memories informed a reply.

## Where memories come from

| Path | Trigger | Best for |
| --- | --- | --- |
| Automatic reflection | Conversation reaches the configured summary rounds | Long-term preferences, project context, relationships, durable facts |
| Agent write tool | The model calls `memorize_long_term_memory` | Explicit "remember this" requests, important agreements, long-running tasks |
| Manual administrator summary | `/lmem summarize [message_count]` | Save the current context immediately or re-summarize the latest N messages |

Summarization produces a persona-styled `summary` used for both memory injection and dashboard display (`persona_summary`), while retrieval content is assembled by code from `summary` and `key_facts` so a single compressed summary cannot drain information density. Custom prompts may still emit a factual `canonical_summary` for consumers such as graph extraction. Memories above the source-retention threshold also store their source messages separately in SQLite. Those messages are not indexed for normal recall, but remain available for Dashboard review, re-summarization, and deep source retrieval by the Agent recall tool.
After a long idle gap, the next conversation turn triggers one catch-up summary immediately instead of waiting for the configured trigger rounds, so a sparse conversation cannot be silently left unsummarized forever.

Near-duplicate summaries merge, but directly opposing Chinese preference statements are saved separately. Similarity alone never deletes a memory. When an automatic summary explicitly provides `superseded_memory_ids`, it marks matching records only after commit and only within the same scope, persona and adapter. Replaced memories remain available for inspection and are excluded from normal recall, recent fillers and duplicate matching.

<div id="recall"></div>

## How recall works

Before the model replies, relevant memories are added as temporary `extra_user_content`. Select a path below to see how it helps. Graph and atom retrieval require the corresponding features.

When AstrBot supplies a caption for an image in the current message, recall can use it with or without a text query. LivingMemory makes no additional vision call. A QQ sticker marked by the platform is excluded. If the host describes a sticker and a photo together, only your text is used.

<MemoryDiagram mode="recall" />

For a single Chinese character, document search first matches tokens and the start of indexed character pairs. It tries vector search if the keyword lookup finds nothing. For longer Chinese phrases, the built-in tokenizer uses adjacent pairs instead of matching every character independently.

Ranking combines:

| Factor | What it does |
| --- | --- |
| Keyword match | BM25 and graph keyword retrieval quickly find concrete entities and phrases |
| Semantic similarity | Vector retrieval handles different wording with similar meaning |
| Graph relationships | Entities and cross-memory edges add structure across facts |
| Importance | Durable preferences and agreements are favored |
| Time decay | Old memories gradually lose weight; only explicit model recall or deep reads count as access, passive injection does not |
| Retrieval boundaries | Candidates can be filtered by minimum importance, vector similarity, and memory type |
| Recent memories | Recent in-scope memories can fill unused slots |
| Recent context | Recall can include recent conversation within a configured age limit to reduce topic drift |

### Opt-in agentic recall (beta)

`agent_tools.enable_agentic_recall_beta` (off by default; requires `agent_tools.enable_recall_tool`) extends active recall into a multi-turn loop within one request:

| Capability | Behavior |
| --- | --- |
| People-centric search | `target="current_speaker"` searches the current speaker's experiences; `start_time`/`end_time` filter by event time; `exclude_ids` and `search_offset` support cursored paging |
| Evidence reading | `read_memory_evidence` returns a memory's active facts and, when the whole source is verifiably visible to the session, its retained text; facts and source are cursor-addressable so a truncated read resumes exactly |
| Shared budget | Tool calls, cumulative tool time and per-call output share one per-request budget; when it is spent the model answers from the evidence it already gathered |
| Add-only rules | The recall rule prompt is injected as a temporary part, never into conversation history or the plugin's message store |

With the switch off, tool registration, retrieval and prompts are identical to the default behavior.

## Who can access which memories?

The same boundaries apply to both memory writes and recall:

| Capability | Behavior |
| --- | --- |
| Memory scopes | `session` isolates each conversation, `user` shares across private and group chats for one platform user, `global` shares broadly, and `legacy` preserves earlier behavior |
| Forced isolation | Selected conversations always keep an independent scope, even when a shared mode is active |
| Memory allowlist | Limits capture, summarization, recall, and Agent memory tools to selected users, groups, or complete session IDs |
| Identity aliases | Maps platform identities to stable names before summarization; graph participants also reuse stable identities instead of splitting on nickname changes |

Scope changes affect newly written memories only. Existing data is not migrated automatically.

## Channel memory

Groups can opt into shared channel memory: summaries are stored in the group's channel scope, and questions from any member recall the personal scope and the channel scope together.

| Capability | Behavior |
| --- | --- |
| Group-wide writes | Group summaries land in `livingmemory:channel:<platform>:<group id>` instead of being isolated per triggering user |
| Merged recall | Group recall searches the current scope and the channel scope together, deduplicating and sharing one `top_k` budget |
| Guaranteed slots | When available, at least one personal and one channel result are kept (`min_user_slots` / `min_channel_slots`, 0-5) |
| Isolation preserved | Persona, adapter and allowlist filters still apply; private and explicit writes keep their own scopes |

This feature is off by default (`channel_memory.enabled=false`); while off, writes and recall behave exactly like the previous version.

## Lifecycle behavior

<MemoryDiagram mode="life" />

| Mechanism | Purpose |
| --- | --- |
| Importance decay | Reduces the weight of old low-value memories |
| Access reinforcement | Frequently recalled memories are more likely to stay relevant |
| Atom TTL | Different fact types can age differently |
| Cleanup or archiving | Low-value memory can be deleted permanently or removed from recall indexes while retained as a recoverable archive |
| Important-memory protection | Memories above a configured threshold are excluded from daily importance decay |
| Source retention | High-importance memories can retain source messages for audit and re-summarization |
| Safe backups | Creates backups before version updates and migrations |

Archived memories do not participate in normal recall. Restoring one from the Dashboard regenerates its embedding and rebuilds BM25, graph, atom, and other derived indexes.

## How large index maintenance stays available

After startup, LivingMemory rebuilds indexes in the background only when needed (a changed provider fingerprint or data left by a migration), so extensive repairs never block plugin readiness:

| Mechanism | Purpose |
| --- | --- |
| Provider fingerprint | A changed embedding provider or model triggers a full vector generation rebuild, even when dimensions are unchanged |
| Batching and checkpoints | Read size, embedding batches, concurrency, and delays are bounded; full vector rebuilds can continue from checkpoints |
| Shadow indexes | BM25, FAISS, and graph data are built in a separate generation and switched only after success; failures leave the live generation intact |
| Concurrent-write reconciliation | Rebuilds finish in a shadow generation and replay writes made during maintenance before switching |
| Visible status | `/lmem status` reports rebuilding, partial, failed, and cancelled states with progress |

See [WebUI management](/en/webui) for data operations and [Configuration](/en/configuration) for all related settings.
