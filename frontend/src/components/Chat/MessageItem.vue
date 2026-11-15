<template>
  <div :class="['message', msg.isUser ? 'user-message' : 'bot-message']">
    <!-- User or finished AI answer -->
    <template v-if="msg.isUser">
      <MessageContent 
        :text="msg.text" 
        :is-user="true" 
        :msg-index="msgIndex" 
      />
    </template>
    
    <template v-else>
      <!-- RAG Thinking/Trace view -->
      <ThinkingTrace 
        v-if="msg.isThinking && !msg.text" 
        :msg="msg" 
        :msg-index="msgIndex" 
      />
      
      <!-- Process and final answer are intentionally separated. -->
      <template v-else>
        <RetrievalTraceDetails :msg="msg" />

        <section class="final-answer">
          <div class="final-answer-label">
            <i class="fas fa-comment-dots"></i>
            <span>最终回答</span>
          </div>

          <MessageContent 
            :text="msg.text" 
            :is-user="false" 
            :msg-index="msgIndex" 
            @cite-click="onCiteClick"
          />
          <ChoicePromptCard
            v-if="msg.choicePrompt"
            :msg="msg"
            :msg-index="msgIndex"
          />
          <FollowupSuggestionCard
            v-if="msg.followups?.length"
            :msg="msg"
            :msg-index="msgIndex"
          />
          <TokenUsageBadge :usage="msg.tokenUsage" />
          <div v-if="msg.ragTrace?.retrieval_backend" class="answer-metrics">
            <span>{{ modeLabel }}</span>
            <span>总耗时 {{ formatMs(msg.ragTrace.total_latency_ms) }}</span>
            <span>检索 {{ formatMs(msg.ragTrace.retrieval_latency_ms) }}</span>
            <span>命中 {{ msg.ragTrace.hits?.length || 0 }}</span>
            <span>版本 {{ msg.ragTrace.data_version || '-' }}</span>
          </div>
          <div v-if="msg.ragTrace?.comparison_id" class="answer-actions">
            <button @click="chatStore.askWithOtherBackend(msgIndex)">
              用另一种方案再问一次
            </button>
            <button @click="chatStore.exportComparisons([msg.ragTrace.comparison_id])">
              导出本次 CSV
            </button>
          </div>
        </section>

        <References 
          ref="referencesRef"
          :msg="msg" 
          :msg-index="msgIndex" 
          @cite-click="onCiteClick"
        />
      </template>
    </template>
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue';
import MessageContent from './MessageContent.vue';
import ThinkingTrace from './ThinkingTrace.vue';
import References from './References.vue';
import RetrievalTraceDetails from './RetrievalTraceDetails.vue';
import TokenUsageBadge from './TokenUsageBadge.vue';
import ChoicePromptCard from './ChoicePromptCard.vue';
import FollowupSuggestionCard from './FollowupSuggestionCard.vue';
import type { Message } from '@/types/chat';
import { computed } from 'vue';
import { useChatStore } from '@/stores/chat';

const props = defineProps<{
  msg: Message;
  msgIndex: number;
}>();

const emit = defineEmits<{
  (e: 'cite-click', msgIndex: number, chunkIndex: number): void;
}>();

const referencesRef = ref<InstanceType<typeof References> | null>(null);
const chatStore = useChatStore();
const modeLabel = computed(() =>
  props.msg.ragTrace?.retrieval_backend === 'excel_hybrid'
    ? '表格 RAG'
    : '知识图谱'
);
const formatMs = (value?: number) =>
  value === undefined || value === null ? '-' : `${Math.round(value)} ms`;

const openReferences = () => {
  referencesRef.value?.openDetails();
};

defineExpose({
  openReferences
});

const onCiteClick = (msgIndex: number, chunkIndex: number) => {
  emit('cite-click', msgIndex, chunkIndex);
};
</script>
