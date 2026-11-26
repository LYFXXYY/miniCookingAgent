<template>
  <div class="app-wrapper">
    <AuthPanel v-if="!authStore.isAuthenticated" />

    <template v-else>
      <!-- Sidebar (Left) -->
      <Sidebar />

      <!-- Main Content Area -->
      <main class="main-content">
        <div class="app-account-bar">
          <span>{{ authStore.currentUser?.username }}</span>
          <button class="auth-switch" @click="signOut">退出登录</button>
        </div>

        <!-- History Sidebar (Slides in on right if enabled) -->
        <HistorySidebar />

        <!-- Chat Area -->
        <ComparisonReport v-if="chatStore.activeNav === 'comparisons'" />
        <ChatArea v-else />
      </main>
    </template>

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
import { ref, provide, watch } from 'vue';
import Sidebar from '@/components/Sidebar.vue';
import HistorySidebar from '@/components/HistorySidebar.vue';
import ChatArea from '@/components/Chat/ChatArea.vue';
import ComparisonReport from '@/components/ComparisonReport.vue';
import AuthPanel from '@/components/AuthPanel.vue';
import ToastContainer from '@/components/ToastContainer.vue';
import ConfirmDialog from '@/components/ConfirmDialog.vue';
import { onMounted, onUnmounted } from 'vue';
import { useChatStore } from '@/stores/chat';
import { useAuthStore } from '@/stores/auth';

const chatStore = useChatStore();
const authStore = useAuthStore();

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

const onUnauthorized = () => authStore.handleLogout();

function signOut() {
  authStore.handleLogout();
}

async function loadWorkspace() {
  await chatStore.fetchBackendStatus();
}

watch(
  () => authStore.isAuthenticated,
  (ready) => {
    if (ready) loadWorkspace().catch(console.error);
  },
);

onMounted(async () => {
  window.addEventListener('unauthorized', onUnauthorized);
  if (authStore.token) {
    try {
      await authStore.fetchMe();
    } catch {
      // fetchMe already clears the session; the login panel renders instead.
    }
  }
});

onUnmounted(() => {
  window.removeEventListener('unauthorized', onUnauthorized);
});
</script>

<style scoped>
.app-account-bar {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 12px;
  padding: 6px 16px;
  font-size: 13px;
  color: var(--text-muted, #6b7280);
}

.app-account-bar button {
  border: 1px solid currentColor;
  background: transparent;
  color: inherit;
  border-radius: 6px;
  padding: 2px 10px;
  font-size: 12px;
  cursor: pointer;
}
</style>
