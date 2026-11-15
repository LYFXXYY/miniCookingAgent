<template>
  <section class="comparison-side" :class="{ missing: !result }">
    <h2>{{ title }}</h2>
    <template v-if="result">
      <p class="comparison-answer">{{ result.answer }}</p>
      <dl>
        <div><dt>总耗时</dt><dd>{{ value(result.total_latency_ms) }} ms</dd></div>
        <div><dt>检索耗时</dt><dd>{{ value(result.retrieval_latency_ms) }} ms</dd></div>
        <div><dt>Token</dt><dd>{{ value(result.total_tokens) }}（{{ result.token_source || '-' }}）</dd></div>
        <div><dt>数据版本</dt><dd>{{ result.data_version || '-' }}</dd></div>
        <div><dt>投影版本</dt><dd>{{ result.projection_version || '-' }}</dd></div>
        <div v-if="result.index_built_at"><dt>索引构建</dt><dd>{{ builtAt }}</dd></div>
        <div><dt>状态</dt><dd>{{ result.status || 'completed' }}</dd></div>
        <div><dt>命中数</dt><dd>{{ result.hits?.length || 0 }}</dd></div>
      </dl>
    </template>
    <p v-else>尚未使用此方案提问。</p>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue';
const props = defineProps<{ title: string; result: any | null }>();
const value = (input: unknown) => input === null || input === undefined ? '-' : input;
const builtAt = computed(() =>
  props.result?.index_built_at
    ? new Date(props.result.index_built_at * 1000).toLocaleString()
    : '-'
);
</script>
