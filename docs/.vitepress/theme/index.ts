import type { Theme } from 'vitepress'
import DefaultTheme from 'vitepress/theme'
import './custom.css'
import CatHome from './CatHome.vue'
import MemoryDiagram from './MemoryDiagram.vue'

export default {
  extends: DefaultTheme,
  enhanceApp({ app }) {
    app.component('CatHome', CatHome)
    app.component('MemoryDiagram', MemoryDiagram)
  },
} satisfies Theme
