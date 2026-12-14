# Commands

LivingMemory commands use the `/lmem` prefix.

| Command | Description |
| --- | --- |
| `/lmem status` | Show memory statistics and, while maintenance is active or abnormal, its state, progress, and message |
| `/lmem diag [compact]` | Inspect database, graph, and backup diagnostics; pass `compact` to `VACUUM` and convert legacy main, graph-document, and conversation databases to `auto_vacuum=INCREMENTAL` (switching back requires running `VACUUM` again) |
| `/lmem search <query> [k]` | Search long-term memories; `k` defaults to 5 |
| `/lmem forget <id>` | Delete a specific memory |
| `/lmem rebuild-index` | Rebuild keyword search and repair missing vectors |
| `/lmem rebuild-index full` | Re-embed all active documents after changing a document prefix. Provider charges may apply. |
| `/lmem rebuild-graph` | Rebuild and compact graph indexes into memory-level vectors |
| `/lmem migrate-scope <target> [apply] [source]` | Migrate existing memories (documents, atoms, graph entries, user profiles and graph-vector document metadata) to a scope; dry-run by default, `apply` writes; optional `source` accepts `all`/`*`/`-` for every source |
| `/lmem webui` | Show WebUI entry information |
| `/lmem summarize [message_count]` | Summarize now; with a count, re-summarize the most recent N messages |
| `/lmem reset` | Reset current session memory context |
| `/lmem cleanup [preview\|exec]` | Clean old memory injection fragments from message history |
| `/lmem trace [n\|id]` | Show recent recall trace summaries; pass a trace id for one detail (routes, rejection reasons, candidates, injected memories) |
| `/lmem diag orphans` | (Admin) Read-only preview of orphan graph-vector candidates not referenced by `graph_entries` (count and sample IDs, no deletion) |
| `/lmem help` | Show help |

Manual summaries use the message window captured at the start. Editing or resetting that conversation cancels the stale summary. Later messages remain pending.

## Index maintenance states

Startup index maintenance runs in the background only when needed (a changed embedding provider fingerprint or data left by a migration). Use `/lmem status` to inspect non-idle states:

| State | Meaning | Recommended action |
| --- | --- | --- |
| `rebuilding` | Indexes are being rebuilt in batches and progress is available | Keep providers available and do not start duplicate rebuilds |
| `partial` | Rebuild finished with tolerated failures | Check provider limits and logs, then run `/lmem rebuild-index` again if needed |
| `failed` | Background maintenance failed; the live index remains in use when a shadow generation did not switch | Fix the reported environment problem and rerun the rebuild |
| `cancelled` | Maintenance was cancelled during plugin stop or reload | The next startup checks again, or rebuild manually after the runtime is stable |

`idle` and `ready` do not add a maintenance section to the status reply.

## Troubleshooting

| Symptom | Try this |
| --- | --- |
| Recently discussed content is not searchable | Run `/lmem summarize` to ensure it has been written into long-term memory |
| A summary is empty or misses details | Use `/lmem summarize 20` for the latest 20 messages, or re-summarize retained source from memory details |
| Memories leak across personas | Check `filtering_settings.use_persona_filtering` |
| Group context is incomplete | Check `session_manager.enable_full_group_capture` |
| Search indexes look inconsistent | Run `/lmem rebuild-index`; for graph issues, run `/lmem rebuild-graph` |
| Old recall degrades after changing the embedding model | Wait for the provider-fingerprint check to trigger a full vector rebuild and monitor `/lmem status` |
| An error names `faiss-cpu 1.14.2` or a core dependency conflict | AstrBot 4.27.1 and the plugin require `faiss-cpu>=1.14.3`; update or repair the Desktop embedded environment and lock instead of overriding a core dependency |
| FAISS reports `Illegal instruction` | The plugin first probes generic instruction mode; if that also fails, install a wheel compatible with the current CPU and Python or move to a compatible runtime |
| FAISS reports an undefined `SuperKMeans` | Python wrappers and the binary extension are mismatched; cleanly reinstall a compatible build in the exact Python environment used by AstrBot |
