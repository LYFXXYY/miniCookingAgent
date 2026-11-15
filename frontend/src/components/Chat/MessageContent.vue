<template>
  <div>
    <div
      ref="contentRef"
      :class="['message-content', { collapsed: isCollapsed }]"
      v-html="parsedHtml"
      @click="onContentClick"
    ></div>
    <button
      v-if="canCollapse"
      class="message-expand-btn"
      @click="isCollapsed = !isCollapsed"
    >
      {{ isCollapsed ? '展开全文' : '收起' }}
    </button>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, onMounted, nextTick, watch } from 'vue';
import { parseMarkdown, escapeHtml } from '@/utils/markdown';

const COLLAPSE_THRESHOLD = 300;

const props = defineProps<{
  text: string;
  isUser: boolean;
  msgIndex?: number | null;
}>();

const emit = defineEmits<{
  (e: 'cite-click', msgIndex: number, chunkIndex: number): void;
}>();

const contentRef = ref<HTMLDivElement | null>(null);
const canCollapse = ref(false);
const isCollapsed = ref(false);

const parsedHtml = computed(() => {
  if (props.isUser) {
    return escapeHtml(props.text);
  }
  return parseMarkdown(props.text, props.msgIndex);
});

const checkHeight = () => {
  if (!contentRef.value) return;
  canCollapse.value = contentRef.value.scrollHeight > COLLAPSE_THRESHOLD + 50;
};

onMounted(() => nextTick(checkHeight));
watch(() => props.text, () => nextTick(checkHeight));

const onContentClick = (e: MouseEvent) => {
  const citeRef = (e.target as HTMLElement).closest('.cite-ref');
  if (!citeRef) return;
  const msgIndexStr = citeRef.getAttribute('data-msg-index');
  const chunkIndexStr = citeRef.getAttribute('data-chunk-index');
  if (msgIndexStr !== null && chunkIndexStr !== null) {
    emit('cite-click', Number(msgIndexStr), Number(chunkIndexStr));
  }
};
</script>
