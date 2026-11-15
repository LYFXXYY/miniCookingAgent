<template>
  <div class="app-wrapper">
    <!-- Sidebar (Left) -->
    <Sidebar />

    <!-- Main Content Area -->
    <main class="main-content">
      <!-- History Sidebar (Slides in on right if enabled) -->
      <HistorySidebar />

      <!-- Chat Area -->
      <ComparisonReport v-if="chatStore.activeNav === 'comparisons'" />
      <ChatArea v-else />
    </main>

    <!-- Global Toast & Confirm -->
    <ToastContainer ref="toastRef" />
    <ConfirmDialog
      :visible="confirmVisible"
      :message="confirmMessage"
      @confirm="onConfirmResolve(true)"
      @cancel="onConfirmResolve(false)"
    />
  </div>
</template>

<script setup lang="ts">
import { ref, provide } from 'vue';
import Sidebar from '@/components/Sidebar.vue';
import HistorySidebar from '@/components/HistorySidebar.vue';
import ChatArea from '@/components/Chat/ChatArea.vue';
import ComparisonReport from '@/components/ComparisonReport.vue';
import ToastContainer from '@/components/ToastContainer.vue';
import ConfirmDialog from '@/components/ConfirmDialog.vue';
import { onMounted } from 'vue';
import { useChatStore } from '@/stores/chat';

const chatStore = useChatStore();

const toastRef = ref<InstanceType<typeof ToastContainer> | null>(null);
const confirmVisible = ref(false);
const confirmMessage = ref('');
let confirmResolver: ((value: boolean) => void) | null = null;

function showToast(message: string, type: 'info' | 'error' | 'success' = 'info', duration?: number) {
  toastRef.value?.addToast(message, type, duration);
}

function showConfirm(message: string): Promise<boolean> {
  confirmMessage.value = message;
  confirmVisible.value = true;
  return new Promise(resolve => {
    confirmResolver = resolve;
  });
}

function onConfirmResolve(value: boolean) {
  confirmVisible.value = false;
  confirmResolver?.(value);
  confirmResolver = null;
}

provide('showToast', showToast);
provide('showConfirm', showConfirm);

onMounted(() => {
  chatStore.fetchBackendStatus().catch(console.error);
});
</script>
