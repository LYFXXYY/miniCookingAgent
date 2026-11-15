<template>
  <section class="comparison-page">
    <header class="comparison-header">
      <div>
        <p class="eyebrow">RETRIEVAL COMPARISON</p>
        <h1>对比报表</h1>
        <p>只展示客观结果与资源消耗，不打分、不自动判优。</p>
      </div>
      <div class="comparison-actions">
        <button class="secondary-action" @click="toggleAll">
          {{ allSelected ? '取消全选' : '全选' }}
        </button>
        <button
          class="primary-action"
          :disabled="chatStore.selectedComparisonIds.length === 0"
          @click="chatStore.exportComparisons()"
        >
          导出所选 CSV
        </button>
        <button class="secondary-action" @click="chatStore.exportComparisons([])">
          导出全部 CSV
        </button>
        <button
          class="secondary-action"
          :disabled="chatStore.selectedComparisonIds.length === 0"
          @click="deleteSelected"
        >
          删除所选
        </button>
      </div>
    </header>

    <div v-if="groups.length === 0" class="comparison-empty">
      暂无对比记录。在任一检索页提问后，点击“用另一种方案再问一次”即可形成完整对比。
    </div>
    <article v-for="group in groups" :key="group.id" class="comparison-card">
      <label class="comparison-select">
        <input
          v-model="chatStore.selectedComparisonIds"
          type="checkbox"
          :value="group.id"
        />
        <span>{{ group.question }}</span>
      </label>
      <div class="comparison-grid">
        <ComparisonSide title="知识图谱检索" :result="group.kg" />
        <ComparisonSide title="表格 RAG 检索" :result="group.excel_hybrid" />
      </div>
      <footer>
        comparison_id: {{ group.id }} · 联网：{{ group.web ? '开启' : '关闭' }}
      </footer>
    </article>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted } from 'vue';
import ComparisonSide from './ComparisonSide.vue';
import { useChatStore } from '@/stores/chat';

const chatStore = useChatStore();
const groups = computed(() => {
  const output = new Map<string, any>();
  for (const item of chatStore.comparisonResults) {
    const current = output.get(item.comparison_id) || {
      id: item.comparison_id,
      question: item.question,
      web: item.allow_web_fallback,
      kg: null,
      excel_hybrid: null,
    };
    current[item.retrieval_backend] = item;
    output.set(item.comparison_id, current);
  }
  return [...output.values()];
});
const allSelected = computed(
  () => groups.value.length > 0
    && groups.value.every((group) => chatStore.selectedComparisonIds.includes(group.id)),
);
const toggleAll = () => {
  chatStore.selectedComparisonIds = allSelected.value
    ? []
    : groups.value.map((group) => group.id);
};
const deleteSelected = async () => {
  if (!confirm('确定删除所选对比记录吗？删除后无法恢复。')) return;
  await chatStore.deleteSelectedComparisons();
};
onMounted(() => chatStore.fetchComparisons());
</script>
