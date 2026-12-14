<script setup lang="ts">
import { computed, ref } from 'vue'
import { useData, withBase } from 'vitepress'
import NoteIcon from './NoteIcon.vue'
defineProps<{ mode: 'recall' | 'tech' | 'life' }>()
const cat = withBase('/favicon.png')
const { lang } = useData()
const en = computed(() => lang.value.startsWith('en'))
const selected = ref(0)
const paths = computed(() =>
  en.value
    ? [
        {
          icon: 'file',
          title: 'Documents',
          hint: 'Words and meaning',
          methods: 'BM25 + FAISS',
          step: 'Fuse and optionally rerank',
          example:
            '“Meet” and “get together” mean much the same thing. Semantic search can find the original invitation.',
        },
        {
          icon: 'web',
          title: 'Graph',
          hint: 'People, places and events',
          methods: 'Keywords + vectors',
          step: 'Fuse graph matches',
          example: 'A link between Star Books and Saturday’s meetup helps connect the place to the plan.',
        },
        {
          icon: 'atom',
          title: 'Atoms',
          hint: 'Facts still in effect',
          methods: 'Full-text search',
          step: 'Group by parent memory',
          example: 'The meeting time can be saved as a separate fact and expire after the event.',
        },
      ]
    : [
        {
          icon: 'file',
          title: '文档检索',
          hint: '匹配用词和语义',
          methods: 'BM25 + FAISS',
          step: '融合排序，可选重排',
          example: '“碰头”和“见面”用词不同，语义相近。即使没有重复原话，也能找回当时的约定。',
        },
        {
          icon: 'web',
          title: '图谱检索',
          hint: '关联人物、地点与事件',
          methods: '关键词 + 向量',
          step: '融合图谱候选',
          example: '如果图谱已记录相关联系，就能把星野书店与周六的见面计划关联起来。',
        },
        {
          icon: 'atom',
          title: '原子检索',
          hint: '查找仍然有效的事实',
          methods: '有效事实全文检索',
          step: '按父记忆归组',
          example: '“周六上午十点集合”可以单独保存为一条事实，约定过期后退出召回。',
        },
      ],
)
const lanes = computed(() =>
  en.value
    ? [
        {
          title: 'Long-term memory',
          items: [
            ['file', 'Save a summary', 'Keep the time, place and context together.'],
            ['clock', 'Adjust its weight', 'Older entries can lose weight over time.'],
            [
              'box',
              'Archive or remove',
              'Archived memories leave normal recall. You can restore them in the dashboard.',
            ],
          ],
        },
        {
          title: 'Memory atoms',
          items: [
            ['atom', 'Extract a fact', 'Meet at 10 am on Saturday.'],
            [
              'heart',
              'Reinforce or decay',
              'Explicit searches and evidence reads can reinforce active facts.',
            ],
            ['clock', 'Stop at expiry', 'A temporary plan can expire sooner than a lasting preference.'],
          ],
        },
      ]
    : [
        {
          title: '长期记忆',
          items: [
            ['file', '保存总结', '记录约定的时间、地点和相关背景。'],
            ['clock', '权重随时间变化', '符合条件的旧记录会逐渐降低权重。'],
            ['box', '归档或清理', '归档后退出正常召回，可在管理页恢复。'],
          ],
        },
        {
          title: '记忆原子',
          items: [
            ['atom', '提取事实', '例如“周六上午十点集合”。'],
            ['heart', '强化或衰减', '显式检索或深读时，可强化有效事实。'],
            ['clock', '到期退出召回', '临时计划和长期偏好可以有不同的有效期。'],
          ],
        },
      ],
)
</script>
<template>
  <figure v-if="mode === 'life'">
    <strong class="headline">{{
      en ? '“Let’s meet at Star Books at ten on Saturday morning.”' : '“周六上午十点，我们在星野书店见。”'
    }}</strong>
    <div class="lanes">
      <section v-for="lane in lanes" :key="lane.title">
        <strong>{{ lane.title }}</strong>
        <div v-for="[icon, title, detail] in lane.items" :key="title" class="state">
          <NoteIcon :name="icon" />
          <div>
            <b>{{ title }}</b
            >{{ detail }}
          </div>
        </div>
      </section>
    </div>
    <figcaption>
      {{
        en
          ? 'Automatic context injection does not count as an explicit access.'
          : '自动注入上下文不会增加主动访问次数。'
      }}
    </figcaption>
  </figure>
  <figure v-else>
    <strong class="headline" v-if="mode === 'tech'">{{
      en ? 'Message → Scope and persona → Cache miss' : '当前消息 → 确定作用域与人格 → 缓存未命中'
    }}</strong>
    <strong class="headline" v-else>{{
      en ? '“When are we getting together on Saturday?”' : '“周六我们几点碰头？”'
    }}</strong>
    <div class="paths">
      <component
        :is="mode === 'tech' ? 'section' : 'button'"
        v-for="(path, i) in paths"
        :key="path.icon"
        :aria-pressed="mode === 'recall' ? selected === i : undefined"
        @click="mode === 'recall' && (selected = i)"
      >
        <NoteIcon :name="path.icon" />
        <b>{{ path.title }}</b>
        <template v-if="mode === 'tech'"
          ><span>{{ path.methods }}</span
          ><span>{{ path.step }}</span></template
        >
        <template v-else
          ><span>{{ path.hint }}</span
          ><span class="choice">{{
            selected === i ? (en ? 'Selected' : '当前路径') : en ? 'See example' : '看示例'
          }}</span></template
        >
      </component>
    </div>
    <div class="merge">
      {{
        mode === 'tech'
          ? en
            ? 'Weight document and graph results, then add parents of matching atoms.'
            : '文档与图谱加权融合，再补入原子命中的父记忆'
          : en
            ? 'Remove duplicates and expired facts. Keep relevant memories.'
            : '去掉重复或失效的内容，留下相关记忆'
      }}
    </div>
    <div class="result" v-if="mode === 'tech'">
      {{
        en
          ? 'Filter active facts → Apply budget → Add temporary context'
          : '有效事实与策略筛选 → 按预算选取 → 临时注入上下文'
      }}
    </div>
    <div class="result" v-else>
      <img :src="cat" alt="" />{{ en ? 'At 10 am, at Star Books.' : '上午十点，在星野书店见。' }}
    </div>
    <figcaption v-if="mode === 'tech'">
      {{
        en
          ? 'Cache hits skip retrieval. Facts are still filtered by their current lifecycle.'
          : '缓存命中时跳过候选检索，仍按当前生命周期筛选有效事实。'
      }}
    </figcaption>
    <figcaption v-else aria-live="polite">
      <strong>{{ paths[selected].title }}</strong> {{ paths[selected].example }}
    </figcaption>
  </figure>
</template>
<style scoped>
figure {
  margin: 24px 0;
  background: var(--tag);
  border: 1px solid var(--stroke);
  border-radius: 18px;
  overflow: hidden;
  font-size: 14px;
  line-height: 1.6;
  color: var(--secondary);
  container-type: inline-size;
}
.headline,
.result,
.merge {
  display: flex;
  justify-content: center;
  align-items: center;
  text-align: center;
  gap: 12px;
  padding: 20px 16px;
  font-size: 16px;
  color: var(--ink);
}
.paths,
.lanes {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  padding: 0 16px 20px;
}
.paths {
  position: relative;
  padding-top: 22px;
  margin: 0 16px;
  padding-inline: 0;
}
.paths::before {
  content: '';
  position: absolute;
  top: 0;
  left: 16.67%;
  width: 66.66%;
  height: 18px;
  border: 2px solid var(--line);
  border-bottom: none;
  border-radius: 14px 14px 0 0;
}
.paths::after {
  content: '';
  position: absolute;
  top: 0;
  left: 50%;
  height: 18px;
  border-left: 2px solid var(--line);
}
.paths > * {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  padding: 8px;
  text-align: center;
}
.paths > * + *,
.lanes > * + * {
  border-left: 1px dashed var(--line);
}
button {
  cursor: pointer;
}
button:hover,
button[aria-pressed='true'] {
  background: var(--milk);
  border-radius: 12px;
}
button:focus-visible {
  outline: 2px solid var(--rasp);
}
svg {
  width: 76px;
  height: 62px;
}
b,
.lanes strong {
  display: block;
  font-size: 16px;
  color: var(--ink);
}
.choice,
figcaption strong,
.lanes strong {
  color: var(--berry);
  font-weight: 650;
}
.merge {
  margin: 0 16px;
  padding: 12px;
  background: var(--milk);
  border-radius: 12px;
  font-size: 14px;
}
.result {
  font-weight: 600;
}
.result img {
  width: 40px;
  border-radius: 10px;
}
figcaption {
  border-top: 1px solid var(--stroke);
  background: var(--vp-c-bg);
  padding: 16px 22px;
  color: var(--vp-c-text-1);
}
figcaption strong {
  margin-right: 8px;
}
.lanes {
  grid-template-columns: 1fr 1fr;
}
.lanes section {
  padding: 0 14px;
}
.state {
  padding: 16px 0;
  display: flex;
  gap: 12px;
  align-items: center;
}
.state + .state {
  border-top: 1px dashed var(--stroke);
}
.state svg {
  width: 56px;
  height: 52px;
}
@container (max-width:550px) {
  .paths,
  .lanes {
    display: block;
    padding-top: 0;
  }
  .paths::before,
  .paths::after {
    display: none;
  }
  .paths > * {
    display: grid;
    width: 100%;
    grid-template-columns: 68px 1fr;
    text-align: left;
    column-gap: 12px;
    row-gap: 0;
  }
  .paths svg {
    grid-row: 1/4;
    width: 62px;
  }
  .paths > * + *,
  .lanes > * + * {
    border-left: 0;
    border-top: 1px dashed var(--line);
  }
  .lanes section {
    padding: 12px 0 0;
  }
}
</style>
