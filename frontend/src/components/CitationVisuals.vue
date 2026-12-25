<script setup>
import { ref, watch } from 'vue'
import { fetchCitationImage } from '../api/sessions'
import { selectCitationVisuals } from '../utils/citationVisuals'

const props = defineProps({
  sessionId: { type: String, required: true },
  messageId: { type: Number, required: true },
  citations: { type: Array, required: true },
  citationHeading: { type: Function, required: true },
  citationPages: { type: Function, required: true },
})
const images = ref([])

watch(() => [props.sessionId, props.messageId, props.citations], ([sessionId, messageId, citations], _, onCleanup) => {
  const controller = new AbortController()
  const urls = new Set()
  let active = true
  onCleanup(() => {
    active = false
    controller.abort()
    for (const url of urls) URL.revokeObjectURL(url)
  })
  images.value = selectCitationVisuals(citations).map(item => ({ ...item, url: '', failed: false }))
  for (const item of images.value) {
    fetchCitationImage(sessionId, messageId, item.citationIndex, controller.signal).then(blob => {
      if (!active) return
      if (!['image/png', 'image/jpeg', 'image/webp'].includes(blob.type)) {
        item.failed = true
        return
      }
      item.url = URL.createObjectURL(blob)
      urls.add(item.url)
    }).catch(() => {
      if (active) item.failed = true
    })
  }
}, { immediate: true })
</script>

<template>
  <section v-if="images.length" class="citation-visuals" aria-label="教材原图">
    <div class="citation-heading-row">
      <strong>教材原图</strong><span>点击图片放大</span>
    </div>
    <div class="citation-visual-grid">
      <figure v-for="item in images" :key="item.citationIndex" class="citation-visual-card">
        <el-image v-if="item.url && !item.failed" class="citation-visual-image"
          :src="item.url" :alt="citationHeading(item.citation, item.citationIndex)"
          :preview-src-list="[item.url]" :preview-teleported="true" fit="contain"
          @error="item.failed = true" />
        <div v-else class="citation-visual-placeholder">{{ item.failed ? '教材图片暂不可显示' : '正在读取教材原图…' }}</div>
        <figcaption>
          <strong>{{ citationHeading(item.citation, item.citationIndex) }}</strong>
          <span>{{ citationPages(item.citation) }} · 引用 {{ item.citation.index || item.citationIndex + 1 }}</span>
        </figcaption>
      </figure>
    </div>
  </section>
</template>

<style scoped>
.citation-visuals { margin-top: 14px; }
.citation-visual-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(220px, 100%), 1fr)); gap: 12px; }
.citation-visual-card { margin: 0; min-width: 0; overflow: hidden; padding: 10px; border: 1px solid #dce4eb; border-radius: 10px; background: #fff; }
.citation-visual-image { display: block; width: 100%; height: 180px; cursor: zoom-in; }
.citation-visual-placeholder { display: grid; place-items: center; min-height: 110px; color: #64748b; font-size: 13px; }
figcaption { display: grid; gap: 5px; margin-top: 10px; color: #475569; font-size: 12px; overflow-wrap: anywhere; }
figcaption strong { color: #24364a; font-size: 13px; }
</style>
