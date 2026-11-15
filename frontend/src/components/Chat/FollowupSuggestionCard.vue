<template>
  <section v-if="suggestions.length" class="followup-card" aria-label="你可能还想问">
    <div class="followup-title">
      <i class="fas fa-arrow-turn-down"></i>
      <span>你可能还想问</span>
    </div>
    <div class="followup-list">
      <button
        v-for="item in suggestions"
        :key="item.key"
        class="followup-option"
        :disabled="isDisabled"
        @click="send(item)"
      >
        <span>{{ item.label }}</span>
        <i class="fas fa-chevron-right"></i>
      </button>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue';
import { useChatStore } from '@/stores/chat';
import type { FollowupSuggestion, Message } from '@/types/chat';

const props = defineProps<{
  msg: Message;
  msgIndex: number;
}>();

const chatStore = useChatStore();
const suggestions = computed(() => props.msg.followups || []);

const latestAssistantIndex = computed(() => {
  for (let index = chatStore.messages.length - 1; index >= 0; index -= 1) {
    if (!chatStore.messages[index].isUser) return index;
  }
  return -1;
});

const isDisabled = computed(() => chatStore.isLoading || props.msgIndex !== latestAssistantIndex.value);

const send = async (item: FollowupSuggestion) => {
  if (isDisabled.value || !item.send_text.trim()) return;
  await chatStore.sendSuggestedFollowup(item.send_text);
};
</script>

<style scoped>
.followup-card {
  margin-top: 12px;
  padding: 10px 12px;
  border: 1px solid rgba(110, 83, 57, 0.24);
  border-radius: 14px;
  background: #fffdf7;
}

.followup-title {
  display: flex;
  gap: 7px;
  align-items: center;
  margin-bottom: 8px;
  color: #795b3a;
  font-size: 0.82rem;
  font-weight: 700;
}

.followup-list {
  display: grid;
  gap: 7px;
}

.followup-option {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  width: 100%;
  padding: 9px 11px;
  border: 1px solid rgba(110, 83, 57, 0.18);
  border-radius: 10px;
  background: #fff;
  color: #493522;
  cursor: pointer;
  font: inherit;
  text-align: left;
}

.followup-option:hover:not(:disabled) {
  background: #fff1cf;
}

.followup-option:disabled {
  cursor: default;
  opacity: 0.55;
}
</style>
