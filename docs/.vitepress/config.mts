import { defineConfig } from 'vitepress'
import { withMermaid } from 'vitepress-plugin-mermaid'

const repo = 'https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory'

const base = process.env.DOCS_BASE || '/astrbot_plugin_livingmemory/'

export default withMermaid(
  defineConfig({
  title: 'LivingMemory',
  description: 'Intelligent long-term memory plugin for AstrBot',
  base,
  cleanUrls: true,
  mermaid: {
    theme: 'base',
    themeVariables: {
      primaryColor: '#fff1f5', primaryTextColor: '#311922', primaryBorderColor: '#c23360',
      lineColor: '#98536c', secondaryColor: '#e1effe', tertiaryColor: '#fff9f9',
      clusterBkg: '#fff9f9', clusterBorder: '#d996a9', actorBkg: '#ffe3eb',
      actorBorder: '#c23360', signalColor: '#452e38', fontFamily: 'Geist, sans-serif'
    }
  },
  lastUpdated: true,
  ignoreDeadLinks: false,
  head: [
    ['link', { rel: 'icon', type: 'image/png', href: base + 'favicon.png' }],
    ['meta', { name: 'theme-color', content: '#c23360' }]
  ],
  locales: {
    root: {
      label: '简体中文',
      lang: 'zh-CN',
      title: 'LivingMemory',
      description: '为 AstrBot 打造的智能长期记忆插件',
      themeConfig: {
        nav: navZh(),
        sidebar: sidebarZh(),
        outline: {
          label: '本页目录',
          level: [2, 3]
        },
        lastUpdated: {
          text: '最后更新',
          formatOptions: {
            dateStyle: 'medium',
            timeStyle: 'short'
          }
        },
        docFooter: {
          prev: '上一页',
          next: '下一页'
        },
        editLink: {
          pattern: `${repo}/edit/master/docs/:path`,
          text: '在 GitHub 上编辑此页'
        }
      }
    },
    en: {
      label: 'English',
      lang: 'en-US',
      title: 'LivingMemory',
      description: 'Intelligent long-term memory plugin for AstrBot',
      themeConfig: {
        nav: navEn(),
        sidebar: sidebarEn(),
        outline: {
          label: 'On this page',
          level: [2, 3]
        },
        lastUpdated: {
          text: 'Last updated',
          formatOptions: {
            dateStyle: 'medium',
            timeStyle: 'short'
          }
        },
        docFooter: {
          prev: 'Previous',
          next: 'Next'
        },
        editLink: {
          pattern: `${repo}/edit/master/docs/:path`,
          text: 'Edit this page on GitHub'
        }
      }
    }
  },
  themeConfig: {
    siteTitle: 'LivingMemory',
    socialLinks: [
      { icon: 'github', link: repo }
    ],
    search: {
      provider: 'local',
      options: {
        locales: {
          root: {
            translations: {
              button: { buttonText: '搜索', buttonAriaLabel: '搜索文档' },
              modal: {
                noResultsText: '没有找到相关内容',
                resetButtonTitle: '清空搜索',
                footer: { selectText: '选择', navigateText: '切换', closeText: '关闭' }
              }
            }
          }
        }
      }
    }
  }
  })
)

function navZh() {
  return [
    { text: '指南', link: '/guide/getting-started' },
    { text: '功能', link: '/features' },
    { text: '版本与升级', link: '/releases' },
    { text: 'WebUI', link: '/webui' },
    {
      text: '开发者',
      items: [
        { text: '架构', link: '/architecture' },
        { text: '外部 API', link: '/external-api' },
        { text: '插件调用', link: '/plugin-service' }
      ]
    }
  ]
}

function navEn() {
  return [
    { text: 'Guide', link: '/en/guide/getting-started' },
    { text: 'Features', link: '/en/features' },
    { text: 'Releases', link: '/en/releases' },
    { text: 'WebUI', link: '/en/webui' },
    {
      text: 'Developers',
      items: [
        { text: 'Architecture', link: '/en/architecture' },
        { text: 'External API', link: '/en/external-api' },
        { text: 'Plugin service', link: '/en/plugin-service' }
      ]
    }
  ]
}

function sidebarZh() {
  return [
    {
      text: '开始使用',
      items: [
        { text: '快速开始', link: '/guide/getting-started' },
        { text: '嵌入模型与 BGE-M3', link: '/guide/embedding-model' },
        { text: '版本与升级', link: '/releases' },
        { text: '配置参考', link: '/configuration' },
        { text: '命令速查', link: '/commands' },
        { text: 'WebUI 管理', link: '/webui' }
      ]
    },
    {
      text: '深入了解',
      items: [
        { text: '功能说明', link: '/features' },
        { text: '技术架构', link: '/architecture' },
        { text: '插件间只读调用', link: '/plugin-service' },
        { text: '外部记忆 API', link: '/external-api' },
        { text: '部署文档站', link: '/deployment' }
      ]
    }
  ]
}

function sidebarEn() {
  return [
    {
      text: 'Get Started',
      items: [
        { text: 'Quick Start', link: '/en/guide/getting-started' },
        { text: 'Embedding Models and BGE-M3', link: '/en/guide/embedding-model' },
        { text: 'Releases and Upgrades', link: '/en/releases' },
        { text: 'Configuration', link: '/en/configuration' },
        { text: 'Commands', link: '/en/commands' },
        { text: 'WebUI', link: '/en/webui' }
      ]
    },
    {
      text: 'Deep Dive',
      items: [
        { text: 'Features', link: '/en/features' },
        { text: 'Architecture', link: '/en/architecture' },
        { text: 'Plugin recall service', link: '/en/plugin-service' },
        { text: 'External Memory API', link: '/en/external-api' },
        { text: 'Docs Deployment', link: '/en/deployment' }
      ]
    }
  ]
}
