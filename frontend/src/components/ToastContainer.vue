<script setup lang="ts">
import { ref } from 'vue';

interface ToastItem {
  id: number;
  type: 'info' | 'error' | 'success';
  message: string;
}

const toasts = ref<ToastItem[]>([]);
let nextId = 0;

function addToast(message: string, type: ToastItem['type'] = 'info', duration = 3000) {
  const id = nextId++;
  toasts.value.push({ id, type, message });
  setTimeout(() => {
    toasts.value = toasts.value.filter(t => t.id !== id);
  }, duration);
}

function removeToast(id: number) {
  toasts.value = toasts.value.filter(t => t.id !== id);
}

defineExpose({ addToast });
</script>

<template>
  <div class="toast-container">
    <TransitionGroup name="toast">
      <div
        v-for="toast in toasts"
        :key="toast.id"
        :class="['toast-item', `toast-${toast.type}`]"
        @click="removeToast(toast.id)"
      >
        {{ toast.message }}
      </div>
    </TransitionGroup>
  </div>
</template>

<style scoped>
.toast-container {
  position: fixed;
  top: 16px;
  right: 16px;
  z-index: 9999;
  display: flex;
  flex-direction: column;
  gap: 8px;
  pointer-events: none;
}

.toast-item {
  padding: 10px 16px;
  border-radius: 6px;
  font-size: 14px;
  line-height: 1.4;
  max-width: 360px;
  word-break: break-word;
  cursor: pointer;
  pointer-events: auto;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.15);
}

.toast-info {
  background: #333;
  color: #fff;
}

.toast-error {
  background: #d32f2f;
  color: #fff;
}

.toast-success {
  background: #2e7d32;
  color: #fff;
}

.toast-enter-active,
.toast-leave-active {
  transition: all 0.3s ease;
}

.toast-enter-from {
  opacity: 0;
  transform: translateX(40px);
}

.toast-leave-to {
  opacity: 0;
  transform: translateY(-20px);
}
</style>
