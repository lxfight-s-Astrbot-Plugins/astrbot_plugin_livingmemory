<p align="center">
  <strong>中文</strong> · <a href="README_en.md">English</a> · <a href="README_ru.md">Русский</a>
</p>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/public/images/cover-zh-dark.webp">
  <img src="docs/public/images/cover-zh.webp" width="100%" alt="LivingMemory · AstrBot 长期记忆插件">
</picture>

<p align="center">
  <a href="https://lxfight-s-astrbot-plugins.github.io/astrbot_plugin_livingmemory/"><strong>使用文档</strong></a> ·
  <a href="https://lxfight-s-astrbot-plugins.github.io/astrbot_plugin_livingmemory/webui"><strong>管理界面</strong></a> ·
  <a href="https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases"><strong>版本下载</strong></a> ·
  <a href="https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/issues"><strong>问题反馈</strong></a>
</p>

LivingMemory 让 AstrBot 记住你的口味、约定和项目进度。聊到相关话题时，它会找回之前的记忆，帮机器人接着聊下去。

> **你**　周六上午十点，我们在星野书店见。<br>
> **过了几天，你问**　周六我们几点碰头？<br>
> **机器人可能回答**　上午十点，在星野书店见。

## 第一次使用

1. 在 AstrBot 插件市场搜索 `astrbot_plugin_livingmemory` 并安装。需要固定版本时，下载[稳定版 2.17.0](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.17.0)。
2. 在 AstrBot 中添加并测试一个**嵌入模型提供商**。例如 `BAAI/bge-m3`（1024 维）。[查看配置步骤](https://lxfight-s-astrbot-plugins.github.io/astrbot_plugin_livingmemory/guide/embedding-model)
3. 打开 LivingMemory 插件配置，在 `provider_settings.embedding_provider_id` 中选择刚才的嵌入模型（AstrBot 4.30.4 起支持，旧版填写 **Provider ID**）。总结模型留空即可使用默认聊天模型。保存并重载插件。

## 确认它记住了

用 AstrBot 管理员账号，在同一会话里聊几轮，提到上面的书店约定。逐条发送以下命令，等总结完成再搜索。

| 命令 | 看什么 |
| --- | --- |
| `/lmem status` | 插件是否正常运行 |
| `/lmem summarize` | 把尚未总结的对话保存为长期记忆 |
| `/lmem search 星野书店` | 结果里有没有书店和见面时间 |

日常使用时，达到设定轮次就会自动总结。想试试换个说法能否找到这段记忆，可以在「召回测试」中输入“周六我们几点碰头？”。

## 管理记忆

进入 **插件 → LivingMemory → 视图 → dashboard**。旧版 AstrBot 的入口叫 `Pages`。

![LivingMemory 常用设置，当前选中均衡预设](docs/public/images/pink-settings-zh.png)

截图来自开发版。新版默认使用「粉色猫咪」，已保存的主题选择会保留。稳定版 2.17.0 的外观有所不同。

| 我想做什么 | 去哪里 |
| --- | --- |
| 少做几次总结，减少模型调用 | 设置 → 常用设置 → 记忆频率，选「精简」 |
| 让不同聊天各自保留记忆 | 设置 → 共享范围，选择按会话隔离 |
| 更正记错的内容 | 记忆管理，搜索关键词后打开详情编辑 |
| 看人物和事件之间的联系 | 知识图谱，切换 2D/3D 视图 |
| 允许其他插件读取记忆 | 在诊断页[按需授权](https://lxfight-s-astrbot-plugins.github.io/astrbot_plugin_livingmemory/plugin-service) |

## 常见问题

**已经能聊天，为什么还要配置嵌入模型？** 聊天模型负责总结，嵌入模型用来找回意思相近的内容。请填写 AstrBot 中的提供商 ID，模型名 `BAAI/bge-m3` 是另一项设置。

**刚聊过却搜不到？** 先确认当前会话已经完成总结，再检查共享范围和人格隔离。已保存但回复没有用到时，打开「诊断 → 召回追踪」查看本次匹配结果。

**准备升级？** 先备份插件数据和配置，再按[升级指南](https://lxfight-s-astrbot-plugins.github.io/astrbot_plugin_livingmemory/releases)操作。

[快速开始](https://lxfight-s-astrbot-plugins.github.io/astrbot_plugin_livingmemory/guide/getting-started) · [命令速查](https://lxfight-s-astrbot-plugins.github.io/astrbot_plugin_livingmemory/commands) · [配置参考](https://lxfight-s-astrbot-plugins.github.io/astrbot_plugin_livingmemory/configuration) · [更新记录](CHANGELOG.md)

从 v1.4.0–v1.4.2 升级时，请先查看[备份与迁移说明](https://lxfight-s-astrbot-plugins.github.io/astrbot_plugin_livingmemory/configuration#备份迁移与清理)。

---

社区支持：QQ 二群 `1129994749`（新群） · [QQ 一群 953245617](https://qm.qq.com/cgi-bin/qm/qr?k=WdyqoP-AOEXqGAN08lOFfVSguF2EmBeO&jump_from=webapi&authKey=tPyfv90TVYSGVhbAhsAZCcSBotJuTTLf03wnn7/lQZPUkWfoQ/J8e9nkAipkOzwh)（已满） · 口令：`lxfight`<br>
开源许可证：[AGPL-3.0](LICENSE)
