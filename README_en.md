<p align="center">
  <a href="README.md">中文</a> · <strong>English</strong> · <a href="README_ru.md">Русский</a>
</p>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/public/images/cover-en-dark.webp">
  <img src="docs/public/images/cover-en.webp" width="100%" alt="LivingMemory · Long-term memory for AstrBot">
</picture>

<p align="center">
  <a href="https://lxfight-s-astrbot-plugins.github.io/astrbot_plugin_livingmemory/en/"><strong>Documentation</strong></a> ·
  <a href="https://lxfight-s-astrbot-plugins.github.io/astrbot_plugin_livingmemory/en/webui"><strong>Dashboard</strong></a> ·
  <a href="https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases"><strong>Downloads</strong></a> ·
  <a href="https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/issues"><strong>Issues</strong></a>
</p>

LivingMemory helps AstrBot remember your preferences, plans and project progress. When a topic comes up again, the bot can pick up where you left off.

> **You** Let’s meet at Star Books at ten on Saturday morning.<br>
> **A few days later** What time are we meeting this weekend?<br>
> **Example reply** Saturday at 10 am, at Star Books.

## First setup

1. Search for `astrbot_plugin_livingmemory` in the AstrBot plugin market and install it. To pin a version, download [stable release 2.17.0](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.17.0).
2. Add and test an **embedding provider** in AstrBot. One option is `BAAI/bge-m3` (1024 dimensions). [Embedding setup guide](https://lxfight-s-astrbot-plugins.github.io/astrbot_plugin_livingmemory/en/guide/embedding-model)
3. In LivingMemory settings, select the embedding model under `provider_settings.embedding_provider_id` on AstrBot 4.30.4 or later. On older versions, enter its **Provider ID**. Leave the summary model blank to use the default chat model. Save and reload the plugin.

## Check your first memory

Use an AstrBot administrator account. Chat for a few turns in one conversation and mention the bookshop plan above. Send these commands separately and wait for the summary to finish before searching.

| Command | What to look for |
| --- | --- |
| `/lmem status` | Check that the plugin is running. |
| `/lmem summarize` | Save the conversation since the last summary. |
| `/lmem search Star Books` | Look for the bookshop and the meeting time. |

Summaries run automatically after the configured number of turns. Try “What time are we meeting this weekend?” in **Recall Test** to see whether different wording finds the same memory.

## Manage memories

Open **Plugins → LivingMemory → Views → dashboard**. Older AstrBot versions call the entry `Pages`.

![LivingMemory common settings with the Balanced preset selected](docs/public/images/pink-settings-en.png)

This preview shows Pink Cat, the new default on the development branch. Saved themes are preserved. Stable release 2.17.0 looks different.

| Goal | Where to go |
| --- | --- |
| Make fewer summary requests | In Common settings, choose the preset with the longest summary interval. |
| Keep conversations separate | In sharing settings, select session isolation. |
| Correct a detail | Search in Memory and edit the entry. |
| Explore people and events | Switch between 2D/3D views in Knowledge Graph. |
| Give another plugin read access | [Create a grant](https://lxfight-s-astrbot-plugins.github.io/astrbot_plugin_livingmemory/en/plugin-service) in Diagnostics. |

## Common questions

**Why do I need embeddings if chat already works?** The chat model writes summaries. The embedding model finds memories with similar meanings. Enter the AstrBot provider ID here. The model name, such as `BAAI/bge-m3`, belongs in the provider settings.

**Why can’t I find a recent chat?** Check that the summary finished and that the session and persona match. If a memory exists but the bot overlooks it, inspect the recall trace in Diagnostics.

**Upgrading?** Back up your plugin data and configuration, then follow the [upgrade guide](https://lxfight-s-astrbot-plugins.github.io/astrbot_plugin_livingmemory/en/releases).

[Quick start](https://lxfight-s-astrbot-plugins.github.io/astrbot_plugin_livingmemory/en/guide/getting-started) · [Commands](https://lxfight-s-astrbot-plugins.github.io/astrbot_plugin_livingmemory/en/commands) · [Configuration](https://lxfight-s-astrbot-plugins.github.io/astrbot_plugin_livingmemory/en/configuration) · [Changelog](CHANGELOG.md)

Upgrading from v1.4.0–v1.4.2? Read the [backup and migration guide](https://lxfight-s-astrbot-plugins.github.io/astrbot_plugin_livingmemory/en/configuration#backup-migration-and-cleanup) first.

---

Community: QQ group 2: `1129994749` (new) · [QQ group 1: 953245617](https://qm.qq.com/cgi-bin/qm/qr?k=WdyqoP-AOEXqGAN08lOFfVSguF2EmBeO&jump_from=webapi&authKey=tPyfv90TVYSGVhbAhsAZCcSBotJuTTLf03wnn7/lQZPUkWfoQ/J8e9nkAipkOzwh) (full) · Password: `lxfight`<br>
License: [AGPL-3.0](LICENSE)
