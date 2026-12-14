<script setup lang="ts">
import { computed, ref } from 'vue'
import { useData, withBase } from 'vitepress'
import NoteIcon from './NoteIcon.vue'
const cat = withBase('/favicon.png')
const { lang } = useData()
const en = computed(() => lang.value.startsWith('en'))
const selected = ref(0)
const examples = computed(() =>
  en.value
    ? [
        {
          title: 'Weekend',
          note: 'Saturday',
          value: '10:00',
          detail: 'Bookshop',
          said: 'Let’s meet at Star Books at ten on Saturday morning.',
          memory: 'Meet at Star Books on Saturday at 10 am.',
          ask: 'What time are we meeting this weekend?',
          reply: 'Saturday at 10 am, at Star Books.',
        },
        {
          title: 'Coffee',
          note: 'Coffee',
          value: 'Oat milk',
          detail: 'No sugar',
          said: 'I like oat milk in my coffee and never add sugar.',
          memory: 'Prefers coffee with oat milk and no sugar.',
          ask: 'Pick a coffee for me?',
          reply: 'How about an unsweetened oat latte?',
        },
        {
          title: 'Project',
          note: 'Up next',
          value: 'Search',
          detail: 'Login done',
          said: 'The login page is done. Search is next.',
          memory: 'Login is complete. The next task is search.',
          ask: 'Where did we leave off?',
          reply: 'You finished the login page. Search is next.',
        },
      ]
    : [
        {
          title: '周末约定',
          note: '周六见面',
          value: '10:00',
          detail: '星野书店',
          said: '周六上午十点，我们在星野书店见。',
          memory: '周六 10 点，约在星野书店碰头。',
          ask: '周六我们几点碰头？',
          reply: '上午十点，在星野书店见。',
        },
        {
          title: '咖啡偏好',
          note: '咖啡偏好',
          value: '无糖',
          detail: '燕麦拿铁',
          said: '我喜欢用燕麦奶，喝咖啡从来不加糖。',
          memory: '偏爱燕麦奶咖啡，习惯无糖。',
          ask: '帮我挑一杯咖啡吧。',
          reply: '试试无糖燕麦拿铁吧。',
        },
        {
          title: '项目进度',
          note: '下一步',
          value: '搜索',
          detail: '登录页已完成',
          said: '我把登录页做完了，下一步接入搜索。',
          memory: '登录页已完成，接下来实现搜索。',
          ask: '上次说好接着做什么？',
          reply: '接着做搜索，登录页已经完成了。',
        },
      ],
)
const example = computed(() => examples.value[selected.value])
const link = (path: string) => withBase((en.value ? '/en/' : '/') + path)
</script>
<template>
  <div class="home">
    <div class="hero">
      <div class="heroInner">
        <div class="intro">
          <h1 class="word">
            Living<span
              >Memory<svg class="mark" viewBox="0 0 380 22" preserveAspectRatio="none">
                <path
                  d="M6 16Q160-5 369 11M33 19Q206 0 347 16"
                  fill="none"
                  stroke-width="5"
                  stroke-linecap="round"
                /></svg
            ></span>
          </h1>
          <p class="slogan">
            {{ en ? 'Give AstrBot a memory that lasts.' : '让 AstrBot 记得我们聊过的事。' }}
          </p>
          <p class="copy" v-if="en">
            AstrBot can remember your preferences, plans and relationships, even when you ask in different
            words.
          </p>
          <p v-else class="copy">
            自动从对话中整理偏好、关系和约定。<br />下次聊天，换个说法也能找回相关记忆。
          </p>
          <div class="buttons">
            <a class="button action" :href="link('guide/getting-started')"
              >{{ en ? 'Get started' : '快速开始' }}
              <svg
                class="icon"
                viewBox="0 0 24 24"
                aria-hidden="true"
                fill="none"
                stroke="currentColor"
                stroke-width="1.85"
                stroke-linecap="round"
                stroke-linejoin="round"
              >
                <path d="M4 12h16m-7-7 7 7-7 7" /></svg
            ></a>
            <a class="button ghost" :href="link('features#recall')"
              ><svg
                class="icon"
                viewBox="0 0 24 24"
                aria-hidden="true"
                fill="none"
                stroke="currentColor"
                stroke-width="1.85"
                stroke-linecap="round"
                stroke-linejoin="round"
              >
                <path d="M12 6Q8 2 2 5v15q6-3 10 0 4-3 10 0V5q-6-3-10 1v14" />
              </svg>
              {{ en ? 'How recall works' : '了解召回原理' }}</a
            >
          </div>
        </div>
        <div class="stage" aria-hidden="true">
          <svg class="blob" viewBox="0 0 550 470">
            <path
              d="M56 260C48 200 69 159 93 125L103 42Q104 15 129 25L209 59Q260 43 324 62L428 25Q443 20 445 43L459 132Q511 182 505 255C504 350 441 428 301 442 152 457 65 386 56 260Z"
              fill="var(--blossom)"
            />
            <g
              fill="none"
              stroke="var(--line)"
              stroke-width="2.2"
              stroke-dasharray="5 8"
              stroke-linecap="round"
            >
              <path
                d="M-28 382C-3 308 95 455 95 352 95 306 15 331 45 373 76 419 176 376 250 300S606 77 516 66Q479 65 518 125"
              />
            </g>
          </svg>
          <div class="photo">
            <img :src="cat" alt="" />
            <div class="tape"></div>
            <div class="caption">
              <svg
                class="icon"
                viewBox="0 0 24 24"
                aria-hidden="true"
                fill="currentColor"
                stroke="currentColor"
                stroke-width="1.85"
                stroke-linecap="round"
                stroke-linejoin="round"
              >
                <path d="M12 21 3.8 13C-4 4 8-1 12 7 16-1 28 4 20.2 13Z" /></svg
              ><b>LivingMemory</b>
            </div>
          </div>
          <div class="bubble">{{ en ? 'Got it!' : '我记住啦！' }}</div>
          <div class="ticket">
            <svg
              class="clip"
              viewBox="0 0 24 57"
              fill="none"
              stroke="currentColor"
              stroke-width="3.7"
              stroke-linecap="round"
            >
              <path d="M3 27V12q0-9 9-9t9 9v31q0 9-7 9t-7-9V19q0-5 4-5t4 5v20" /></svg
            ><span>{{ example.note }}</span
            ><strong>{{ example.value }}</strong
            ><small>{{ example.detail }}</small>
          </div>
          <svg class="doodles" viewBox="0 0 550 470">
            <g class="doodle-ink">
              <path d="M40 62 27 45m26 11-3-19M28 76 9 71M497 260l17-9m-15 21 26 3m-30 8 10 13" />
              <path
                d="M463 203q19-8 30-31c14-31-23-38-29-9-14-34-54-7-26 20Z"
                fill="#ff9fbb"
                stroke="#381724"
              />
            </g>
            <path
              transform="translate(106 269) scale(1.2)"
              d="M0-27C3-7 7-4 21 0 7 2 3 6 0 26-3 6-7 2-21 0-7-4-3-7 0-27Z"
              fill="#ffde78"
              stroke="#321825"
              stroke-linejoin="round"
              stroke-width="2.2"
              vector-effect="non-scaling-stroke"
            />
            <path
              transform="translate(62 248) scale(0.5)"
              d="M0-27C3-7 7-4 21 0 7 2 3 6 0 26-3 6-7 2-21 0-7-4-3-7 0-27Z"
              fill="#fff7e0"
              stroke="#321825"
              stroke-linejoin="round"
              stroke-width="2.2"
              vector-effect="non-scaling-stroke"
            />
            <path
              transform="translate(492 101) scale(0.95)"
              d="M0-27C3-7 7-4 21 0 7 2 3 6 0 26-3 6-7 2-21 0-7-4-3-7 0-27Z"
              fill="#ffde78"
              stroke="#321825"
              stroke-linejoin="round"
              stroke-width="2.2"
              vector-effect="non-scaling-stroke"
            />
            <path
              transform="translate(470 63) scale(0.425)"
              d="M0-27C3-7 7-4 21 0 7 2 3 6 0 26-3 6-7 2-21 0-7-4-3-7 0-27Z"
              fill="#fff7e0"
              stroke="#321825"
              stroke-linejoin="round"
              stroke-width="2.2"
              vector-effect="non-scaling-stroke"
            />
            <path
              transform="translate(355 422) scale(0.55)"
              d="M0-27C3-7 7-4 21 0 7 2 3 6 0 26-3 6-7 2-21 0-7-4-3-7 0-27Z"
              fill="#ffdee6"
              stroke="#321825"
              stroke-linejoin="round"
              stroke-width="2.2"
              vector-effect="non-scaling-stroke"
            />
            <g transform="translate(122 388) rotate(-20) scale(1.07)">
              <g fill="#faa4bd" stroke="#341923" stroke-width="2.2">
                <path
                  d="M-18 14q-10-9 2-17 5-3 9-10 7-9 14 0 4 7 9 10 12 8 2 17-5 4-14 0-4-1-8 0-9 4-14 0Z"
                />
                <ellipse cx="-24" cy="-12" rx="5.5" ry="8" transform="rotate(-28 -24 -12)" />
                <ellipse cx="-9" cy="-26" rx="6" ry="8.5" transform="rotate(-11 -9 -26)" />
                <ellipse cx="9" cy="-26" rx="6" ry="8.5" transform="rotate(11 9 -26)" />
                <ellipse cx="24" cy="-12" rx="5.5" ry="8" transform="rotate(28 24 -12)" />
              </g>
            </g>
          </svg>
        </div>
      </div>
    </div>
    <div class="contents">
      <div class="heading">
        <h2>{{ en ? 'From a chat to a memory' : '从一句话到一条记忆' }}</h2>
        <div class="examples" role="group" :aria-label="en ? 'Examples' : '对话示例'">
          <button
            v-for="(item, i) in examples"
            :key="item.title"
            :aria-pressed="i === selected"
            @click="selected = i"
          >
            {{ item.title }}
          </button>
        </div>
      </div>
      <div class="steps">
        <section>
          <div class="blocklabel">
            <NoteIcon class="ill" name="talk" />{{ en ? 'You said' : '前几天，你说' }}
          </div>
          <p>“{{ example.said }}”</p>
        </section>
        <section>
          <div class="blocklabel">
            <NoteIcon class="ill" name="memo" />{{ en ? 'Saved memory' : '整理成记忆' }}
          </div>
          <p>{{ example.memory }}</p>
        </section>
        <section>
          <div class="blocklabel">
            <NoteIcon class="ill" name="search" />{{ en ? 'Later, you ask' : '后来，你问' }}
          </div>
          <p>“{{ example.ask }}”</p>
        </section>
      </div>
      <div class="chatEnd">
        <img :src="cat" alt="" />
        <div aria-live="polite">
          <b>{{ en ? 'Example reply' : '回复示例' }}</b
          >{{ example.reply }}
        </div>
        <a class="link" :href="link('webui')"
          >{{ en ? 'Manage memories' : '管理记忆' }}
          <svg
            class="icon"
            viewBox="0 0 24 24"
            aria-hidden="true"
            fill="none"
            stroke="currentColor"
            stroke-width="1.85"
            stroke-linecap="round"
            stroke-linejoin="round"
          >
            <path d="M4 12h16m-7-7 7 7-7 7" /></svg
        ></a>
      </div>
    </div>
  </div>
</template>
<style scoped>
.home {
  line-height: 1.65;
}
h2 {
  font-weight: 700;
}
button {
  cursor: pointer;
}
h1,
h2,
p {
  margin: 0;
}
h1,
h2 {
  line-height: 1.25;
  color: var(--ink);
  letter-spacing: -0.03em;
}
svg {
  display: block;
  flex: none;
}
.icon {
  width: 19px;
  height: 19px;
  vertical-align: middle;
}
.buttons,
.button,
.heading,
.examples,
.link,
.blocklabel,
.steps {
  display: flex;
  align-items: center;
}
.hero {
  background: var(--canvas);
  position: relative;
  overflow: hidden;
}

.heroInner {
  display: grid;
  align-items: center;
  grid-template-columns: 54% 46%;
  width: min(84%, 1196px);
  margin: auto;
  min-height: clamp(500px, 38.6vw, 654px);
  padding: 36px 0 44px;
  position: relative;
}
.intro {
  z-index: 1;
  position: relative;
}
.word {
  font-size: clamp(54px, 6.24vw, 96px);
  font-weight: 755;
  letter-spacing: -0.042em;
  line-height: 1.15;
  position: relative;
  width: max-content;
  white-space: nowrap;
  color: var(--ink);
  margin-left: -0.048em;
}
.word span {
  margin-left: 0.025em;
  color: var(--rasp);
  position: relative;
  z-index: 0;
}
.word .mark {
  position: absolute;
  top: 90%;
  left: 3%;
  width: 100%;
  height: 19%;
  z-index: -1;
  color: var(--pink);
}
.mark path {
  stroke: currentColor;
}
.slogan {
  font-size: clamp(24px, 2.16vw, 34px);
  font-weight: 710;
  line-height: 1.45;
  letter-spacing: -0.04em;
  margin-top: 32px;
  color: var(--ink);
}
.copy {
  font-size: 17px;
  color: var(--secondary);
  line-height: 1.84;
  margin-top: 14px;
  max-width: 460px;
  text-wrap: balance;
}
.buttons {
  gap: 17px;
  margin-top: 34px;
}
.button {
  padding: 12px 22px;
  font-size: 15px;
  font-weight: 620;
  gap: 14px;
  border-radius: 13px;
  line-height: 1.5;
  min-height: 48px;
  transition:
    transform 0.18s,
    background 0.18s;
  justify-content: center;
}
.button:hover {
  transform: translateY(-2px);
}
.action {
  color: var(--ctat);
  background: var(--cta);
}
.action:hover {
  background: var(--berry);
  color: var(--base);
}
.ghost {
  background: var(--base);
  color: var(--ink);
  border: 1px solid var(--stroke);
}
.ghost:hover {
  border-color: var(--pink);
  background: var(--tag);
}
.ghost .icon {
  color: var(--rasp);
}
.hero:before {
  content: '';
  width: 72%;
  position: absolute;
  inset: 0 0 0 auto;
  background-image: radial-gradient(var(--dots) 1px, transparent 1.2px);
  background-size: 15px 15px;
  opacity: 0.24;
  mask-image: linear-gradient(90deg, transparent 5%, #000);
}
.hero:after {
  content: '';
  position: absolute;
  pointer-events: none;
  right: -8vw;
  top: 45%;
  width: 64%;
  height: 65%;
  border: 1.5px dashed var(--line);
  border-radius: 50%;
  transform: rotate(-18deg);
  opacity: 0.5;
}
.stage {
  position: relative;
  isolation: isolate;
  aspect-ratio: 1.17;
  width: 100%;
  z-index: 2;
  container-type: inline-size;
}
.blob {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  overflow: visible;
}
.photo {
  background: #fffcf8;
  border: 2px solid #36202a;
  border-radius: 4.2%;
  position: absolute;
  left: 23%;
  top: 13%;
  width: 57%;
  height: 77%;
  transform: rotate(6deg);
  color: #331821;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: space-between;
  padding: 2.4% 2.4% 1.5%;
  box-shadow: 4px 6px 0 #311922;
  z-index: 1;
}
.photo img {
  width: 100%;
  display: block;
  border-radius: 2%;
  object-fit: contain;
  background: #faf9f5;
  min-height: 0;
  height: 87%;
  border: 1px solid #f1e2e0;
}
.photo .caption {
  display: flex;
  justify-content: center;
  align-items: center;
  height: 13%;
  gap: 1.5cqw;
  font-weight: 700;
  letter-spacing: 0.01em;
  font-size: 3.2cqw;
  line-height: 1;
  padding-top: 0.8cqw;
}
.photo .caption b {
  color: #ce4273;
  font-weight: 780;
}
.caption .icon {
  width: 3.4cqw;
  height: 3.4cqw;
  color: #c53664;
}
.tape {
  position: absolute;
  width: 43%;
  height: 10.5%;
  left: 27%;
  top: -5.5%;
  transform: rotate(-12deg);
  background: repeating-linear-gradient(135deg, #fb9ab5 0 6px, #ffccda 6px 11px);
  opacity: 0.96;
  clip-path: polygon(
    0% 0%,
    100% 0%,
    98% 15%,
    100% 30%,
    98% 45%,
    100% 60%,
    98% 76%,
    100% 100%,
    0 100%,
    2% 80%,
    0 60%,
    2% 42%,
    0 25%,
    2% 12%
  );
}
.bubble {
  position: absolute;
  z-index: 2;
  left: 7%;
  top: 15%;
  transform: rotate(-9deg);
  color: #341923;
  font-size: 3.65cqw;
  font-weight: 720;
  letter-spacing: 0.01em;
  padding: 2.1cqw 3.4cqw;
  line-height: 1.45;
  background: #fff;
  border: 1.8px solid #381e29;
  border-radius: 50px;
}
.bubble:before {
  position: absolute;
  content: '';
  background: #fff;
  bottom: -1.53cqw;
  right: 6cqw;
  width: 3cqw;
  height: 3cqw;
  transform: rotate(30deg) skew(10deg, 10deg);
  border-right: 1.8px solid #381e29;
  border-bottom: 1.8px solid #381e29;
}
.ticket {
  position: absolute;
  right: 1%;
  bottom: 10%;
  width: 29%;
  aspect-ratio: 1.07;
  z-index: 3;
  transform: rotate(-12deg);
  color: #241c29;
  font-size: 3.25cqw;
  font-weight: 650;
  line-height: 1.25;
  background: #dbeafe;
  border: 1.8px solid #301722;
  box-shadow: 2px 3px #301722;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 1.4cqw;
  border-radius: 5%;
  background-image:
    linear-gradient(#7da9da35 1px, transparent 1px), linear-gradient(90deg, #7da9da35 1px, transparent 1px);
  background-size: 3.5cqw 3.5cqw;
}
.ticket strong {
  font-size: 6.3cqw;
  color: #204f88;
  letter-spacing: -0.06em;
  line-height: 1.2;
}
.ticket .clip {
  position: absolute;
  right: 12%;
  top: -17%;
  width: 4.2cqw;
  transform: rotate(16deg);
  color: #403745;
}
.ticket small {
  font-size: 2.7cqw;
}
.doodles {
  position: absolute;
  left: 0;
  top: 0;
  width: 100%;
  height: 100%;
  z-index: 4;
  pointer-events: none;
  overflow: visible;
}
.doodle-ink {
  stroke: var(--ink);
  stroke-width: 2.6;
  stroke-linecap: round;
  stroke-linejoin: round;
  fill: none;
}
.contents {
  max-width: 1196px;
  width: 84%;
  margin: auto;
  padding: 58px 0 75px;
}
.heading {
  justify-content: space-between;
  gap: 20px;
  flex-wrap: wrap;
}
.heading h2 {
  font-size: clamp(27px, 2.45vw, 37px);
  font-weight: 730;
}
.examples {
  gap: 24px;
}
.examples button {
  color: var(--secondary);
  font-size: 15px;
  padding: 7px 2px 10px;
  position: relative;
}
.examples [aria-pressed='true'] {
  color: var(--berry);
  font-weight: 700;
}
.examples [aria-pressed='true']:after {
  content: '';
  position: absolute;
  inset: auto 0 -1px;
  height: 3px;
  background: var(--rasp);
  border-radius: 2px;
}
.steps {
  align-items: flex-start;
  gap: 8%;
  margin-top: 39px;
}
.steps section {
  width: 28%;
  flex-shrink: 0;
  position: relative;
}
.blocklabel {
  gap: 16px;
  font-size: 20px;
  font-weight: 700;
  color: var(--ink);
}
.blocklabel .ill {
  width: 68px;
  height: 61px;
}
.steps section p {
  font-size: 16px;
  line-height: 1.85;
  margin-top: 12px;
  color: var(--body);
  text-wrap: pretty;
}
.steps section:not(:last-child):after {
  content: '';
  position: absolute;
  left: 97%;
  top: 36px;
  width: 25%;
  height: 12px;
  border-top: 2px dashed var(--line);
  border-radius: 50%;
}
.steps section:not(:last-child):before {
  position: absolute;
  left: 119%;
  content: '';
  top: 35px;
  transform: rotate(63deg);
  width: 7px;
  height: 7px;
  border: solid var(--line);
  border-width: 2px 2px 0 0;
}
.link {
  font-weight: 620;
  gap: 9px;
  color: var(--berry);
  font-size: 15px;
  width: fit-content;
}
@media (max-width: 1030px) {
  .heroInner,
  .contents {
    width: 89%;
  }
  .heroInner {
    min-height: 466px;
  }
  .word {
    font-size: 6.45vw;
  }
  .copy {
    font-size: 15px;
    max-width: 350px;
  }
  .slogan {
    font-size: 2.4vw;
    margin-top: 25px;
  }
  .buttons {
    gap: 10px;
    margin-top: 25px;
  }
  .button {
    padding: 10px 15px;
    min-height: 43px;
    font-size: 14px;
  }
  .heading h2 {
    font-size: 28px;
  }
  .steps {
    gap: 6%;
  }
  .steps section {
    width: 29.33%;
  }
  .steps section p {
    font-size: 15px;
  }
  .blocklabel {
    gap: 10px;
    font-size: 17px;
  }
  .blocklabel .ill {
    width: 56px;
    height: 54px;
  }
  .methods {
    font-size: 13px;
  }
}
@media (max-width: 815px) {
  .heroInner {
    min-height: 411px;
  }
  .contents {
    padding: 41px 0;
  }
  .heading h2 {
    font-size: 26px;
  }
  .steps section:not(:last-child):after,
  .steps section:not(:last-child):before {
    display: none;
  }
  .heading {
    gap: 14px;
  }
  .examples {
    gap: 16px;
  }
  .blocklabel {
    font-size: 16px;
  }
  .stage .photo {
    box-shadow: 2px 3px #311922;
  }
  .stage .ticket {
    box-shadow: 1px 2px #311922;
  }
}
@media (max-width: 716px) {
  .heroInner {
    display: flex;
    flex-direction: column;
    text-align: center;
    justify-content: center;
    gap: 20px;
    padding: 41px 0 24px;
  }
  .intro {
    width: 100%;
  }
  .word {
    font-size: min(11.4vw, 64px);
    margin: auto;
  }
  .slogan {
    margin-top: 19px;
    font-size: clamp(18px, 4.5vw, 23px);
  }
  .copy {
    font-size: 14px;
    line-height: 1.7;
    max-width: 315px;
    margin: 10px auto 0;
    text-wrap: balance;
  }
  .buttons {
    justify-content: center;
    gap: 12px;
    margin-top: 20px;
  }
  .hero .stage {
    width: min(91%, 375px);
    margin-top: 1px;
  }
  .hero:before {
    width: 100%;
    height: 62%;
    top: auto;
    mask-image: linear-gradient(0deg, #000 75%, transparent);
  }
  .hero:after {
    height: 39%;
    top: 60%;
    width: 125%;
  }
  .contents {
    padding: 33px 0 38px;
  }
  .heading {
    align-items: start;
    flex-direction: column;
  }
  .heading h2 {
    font-size: 25px;
  }
  .examples button {
    padding: 5px 0 6px;
    font-size: 14px;
  }
  .steps {
    flex-direction: column;
    gap: 23px;
    margin-top: 24px;
  }
  .steps section {
    width: 100%;
    position: relative;
    padding-left: 81px;
  }
  .blocklabel {
    font-size: 17px;
  }
  .blocklabel .ill {
    width: 62px;
    position: absolute;
    top: 8px;
    left: 0;
    height: 56px;
  }
  .steps section p {
    margin-top: 4px;
    font-size: 14px;
    line-height: 1.7;
  }
}
.chatEnd {
  display: flex;
  align-items: center;
  gap: 18px;
  margin-top: 39px;
  padding: 22px 27px;
  background: var(--canvas);
  border-radius: 17px;
}
.chatEnd img {
  width: 45px;
  height: 45px;
  border-radius: 11px;
}
.chatEnd b {
  font-size: 14px;
  color: var(--berry);
  display: block;
}
.chatEnd .link {
  margin-left: auto;
}
@media (max-width: 716px) {
  .chatEnd {
    padding: 16px;
    display: grid;
    grid-template-columns: 44px 1fr;
    gap: 12px;
    font-size: 14px;
    margin-top: 24px;
  }
  .chatEnd .link {
    grid-column: 2;
    margin-left: 0;
    font-size: 13px;
  }
  .chatEnd img {
    width: 41px;
    height: 41px;
  }
}

@media (max-width: 350px) {
  .button {
    font-size: 13px;
    padding: 9px 10px;
    gap: 7px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .button {
    transition: none;
  }
}
</style>
