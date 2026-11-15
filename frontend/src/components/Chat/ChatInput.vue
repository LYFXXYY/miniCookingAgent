<template>
  <div class="input-area-wrapper">
    <div class="input-area">
      <button class="attach-btn"><i class="fas fa-paperclip"></i></button>
      
      <textarea 
        v-model="chatStore.activeChannel.userInput"
        @keydown="handleKeyDown"
        @compositionstart="handleCompositionStart"
        @compositionend="handleCompositionEnd"
        @input="autoResize"
        :placeholder="placeholder"
        :disabled="pageDisabled || speech.isActive.value"
        rows="1"
        ref="textareaRef"
      ></textarea>

      <button
        type="button"
        class="mic-btn"
        :class="{ recording: speech.isRecording.value, active: speech.isActive.value }"
        :disabled="pageDisabled || chatStore.activeChannel.isLoading || speech.phase.value === 'finalizing'"
        :title="speech.isActive.value ? '结束语音输入' : '语音输入'"
        :aria-label="speech.isActive.value ? '结束语音输入' : '开始语音输入'"
        :aria-pressed="speech.isActive.value"
        @click="speech.toggle"
      >
        <i :class="speech.phase.value === 'finalizing' ? 'fas fa-spinner fa-spin' : 'fas fa-microphone'"></i>
      </button>
      
      <button 
        v-if="chatStore.activeChannel.isLoading"
        @click="chatStore.handleStop" 
        class="send-btn stop-btn" 
        title="终止回答"
      >
        <i class="fas fa-stop"></i>
      </button>
      
      <button 
        v-else 
        @click="onSend" 
        class="send-btn" 
        :disabled="pageDisabled"
        title="发送"
      >
        <i class="fas fa-paper-plane"></i>
      </button>
    </div>
    <div v-if="speech.errorMessage.value" class="asr-feedback asr-error" role="alert">
      {{ speech.errorMessage.value }}
    </div>
    <div v-else-if="speech.statusMessage.value" class="asr-feedback" aria-live="polite">
      {{ speech.statusMessage.value }}
    </div>
    <div v-if="chatStore.activeStatus?.ready === false" class="index-warning">
      表格索引不可用。请运行：
      <code>{{ chatStore.activeStatus?.build_command }}</code>
      （不会自动回退到知识图谱）
    </div>
    <div class="footer-text">迷你烹饪问答机器人会结合工具结果回答，重要结论仍建议你核对来源。</div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, nextTick, onBeforeUnmount, watch } from 'vue';
import { useChatStore } from '@/stores/chat';
import { useSpeechInput } from '@/composables/useSpeechInput';

const chatStore = useChatStore();
const textareaRef = ref<HTMLTextAreaElement | null>(null);
const speech = useSpeechInput(textareaRef);
const isComposing = ref(false);
const pageDisabled = computed(
  () => chatStore.activeBackend === 'excel_hybrid' && chatStore.activeStatus?.ready !== true,
);
const placeholder = computed(() =>
  chatStore.activeBackend === 'kg'
    ? '在知识图谱检索页提问... (Shift+Enter 换行)'
    : '在表格 RAG 检索页提问... (Shift+Enter 换行)'
);

const handleCompositionStart = () => {
  isComposing.value = true;
};

const handleCompositionEnd = () => {
  isComposing.value = false;
};

const handleKeyDown = (event: KeyboardEvent) => {
  if (event.key === 'Enter' && !event.shiftKey && !isComposing.value) {
    event.preventDefault();
    onSend();
  }
};

const autoResize = () => {
  if (textareaRef.value) {
    textareaRef.value.style.height = 'auto';
    textareaRef.value.style.height = textareaRef.value.scrollHeight + 'px';
  }
};

const resetTextareaHeight = () => {
  if (textareaRef.value) {
    textareaRef.value.style.height = 'auto';
  }
};

watch(
  () => chatStore.focusInputRequestedAt,
  async () => {
    await nextTick();
    textareaRef.value?.focus();
  }
);

watch(
  () => [chatStore.activeBackend, chatStore.activeChannel.sessionId],
  () => {
    if (speech.isActive.value) void speech.cancel();
  },
);

onBeforeUnmount(() => {
  if (speech.isActive.value) void speech.cancel();
});

const onSend = async () => {
  const text = chatStore.activeChannel.userInput.trim();
  if (!text || chatStore.activeChannel.isLoading || isComposing.value || pageDisabled.value || speech.isActive.value) return;

  await chatStore.handleSend();
  
  await nextTick();
  resetTextareaHeight();
};
</script>
