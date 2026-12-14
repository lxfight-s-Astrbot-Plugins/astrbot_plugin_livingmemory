<script setup lang="ts">
defineProps<{ name: string }>()
</script>
<template>
  <svg
    aria-hidden="true"
    viewBox="0 0 96 76"
    fill="none"
    stroke="#382129"
    stroke-width="2.1"
    stroke-linecap="round"
    stroke-linejoin="round"
  >
    <g v-if="name === 'talk'">
      <path d="M50 20h27q11 0 11 12v13q0 11-10 11l3 11-16-10H49Q37 57 37 44V31Q37 20 50 20Z" fill="#b9d9ff" />
      <path d="M22 11H54Q66 11 66 23V40Q66 50 54 50H35L18 60 20 50Q8 50 8 39V23Q8 11 22 11Z" fill="#ffd3e1" />
      <path d="M23 25h29M23 35h18M74 15l5-8m2 11 8-2" />
      <path d="M77 36q-4-7-7-2t7 11q9-6 6-11t-6 2Z" fill="white" />
    </g>
    <g v-if="name === 'memo'">
      <g transform="rotate(-9 44 37)">
        <rect x="20" y="10" width="54" height="58" rx="6" fill="#ffc3d6" />
        <rect x="17" y="7" width="52" height="56" rx="6" fill="#fff9ee" />
        <path d="M29 4v8M43 4v8M57 4v8M27 25h31M27 35h23M27 45h11" />
        <path d="m46 54 4-9L77 20q6-5 9 4L58 51Z" fill="#ff9fbb" />
        <path d="m50 45 8 6m14-26 9 6" />
      </g>
    </g>
    <g v-if="name === 'search'">
      <path d="M45 28h29q12 0 12 12v10q0 11-10 12l3 9-16-9H46Z" fill="#ffb4cb" />
      <circle cx="38" cy="30" r="23" fill="#cbe5ff" />
      <path d="M23 30q0-9 9-13M55 46l7 7M35 37l-5-5m5 5 11-12" />
      <path d="m58 53 7-7 17 17q3 5-5 7Z" fill="#ffe6ab" />
    </g>
    <g v-if="name === 'file'">
      <g transform="rotate(8 48 38)"><rect x="29" y="10" width="45" height="56" rx="5" fill="#b9daff" /></g>
      <path fill="#fff9f6" d="M21 7h32l13 14v42H21Z" />
      <path d="M53 7v14h13M30 30h25M30 39h19M30 48h13" />
      <g transform="translate(67 56) rotate(-9) scale(.59)">
        <g fill="#faa4bd" stroke="#341923" stroke-width="2.2">
          <path d="M-18 14q-10-9 2-17 5-3 9-10 7-9 14 0 4 7 9 10 12 8 2 17-5 4-14 0-4-1-8 0-9 4-14 0Z" />
          <ellipse cx="-24" cy="-12" rx="5.5" ry="8" transform="rotate(-28 -24 -12)" />
          <ellipse cx="-9" cy="-26" rx="6" ry="8.5" transform="rotate(-11 -9 -26)" />
          <ellipse cx="9" cy="-26" rx="6" ry="8.5" transform="rotate(11 9 -26)" />
          <ellipse cx="24" cy="-12" rx="5.5" ry="8" transform="rotate(28 24 -12)" />
        </g>
      </g>
    </g>
    <g v-if="name === 'web'">
      <path d="M15 45 40 12l21 21 19-19m-19 19 19 25-39 5-26-18 46-12-20 30-1-51" fill="none" />
      <circle cx="15" cy="45" r="7" fill="#ffe5ec" />
      <circle cx="40" cy="12" r="7" fill="#c2e1ff" />
      <circle cx="61" cy="33" r="11" fill="#fa9bb6" />
      <circle cx="80" cy="14" r="7" fill="#c2e1ff" />
      <circle cx="80" cy="58" r="7" fill="#ffe5ec" />
      <circle cx="41" cy="63" r="7" fill="#c2e1ff" />
    </g>
    <g v-if="name === 'atom'">
      <g transform="translate(48,38)">
        <ellipse rx="39" ry="13" />
        <ellipse rx="39" ry="13" transform="rotate(60)" />
        <ellipse rx="39" ry="13" transform="rotate(-60)" />
        <circle r="8" fill="#f8acc0" />
        <circle cx="30" cy="-8" r="5" fill="#a8d3ff" />
      </g>
    </g>
    <g v-if="name === 'clock'">
      <circle cx="48" cy="38" r="29" fill="#ffbfd1" />
      <circle cx="48" cy="38" r="22" fill="#fffaf8" />
      <path d="M48 22v16l12 7M27 12 19 20M69 12l8 8M31 62l-6 7M64 62l6 7" />
      <circle cx="48" cy="38" r="2.6" fill="#301722" />
    </g>
    <g v-if="name === 'box'">
      <path d="M18 22h60v39H18z" fill="#c1deff" />
      <path d="M13 14h70v12H13Z" fill="#ffdfeb" />
      <path d="M39 34h18v10H39Z" fill="#fff" />
    </g>
    <g v-if="name === 'heart'">
      <path d="M48 65Q3 36 17 18 31 3 48 22 65 3 79 18 93 36 48 65Z" fill="#ffb2ca" />
      <path d="M26 28q2-9 10-6" stroke="white" stroke-width="4" />
      <path
        transform="translate(78 48) scale(0.475)"
        d="M0-27C3-7 7-4 21 0 7 2 3 6 0 26-3 6-7 2-21 0-7-4-3-7 0-27Z"
        fill="#ffda78"
        stroke="#321825"
        stroke-linejoin="round"
        stroke-width="2.2"
        vector-effect="non-scaling-stroke"
      />
    </g>
  </svg>
</template>
<style scoped>
svg {
  flex: none;
  overflow: visible;
}
ellipse,
g > path[fill='none'] {
  stroke: var(--ink);
}
</style>
