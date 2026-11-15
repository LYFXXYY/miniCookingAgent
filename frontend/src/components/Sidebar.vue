<template>
  <aside class="sidebar">
    <div class="sidebar-header">
      <div class="logo-icon">
        <i class="fas fa-utensils"></i>
      </div>
      <div>
        <h2>迷你烹饪</h2>
        <p class="sidebar-subtitle">Cooking QA Bot</p>
      </div>
    </div>
    <nav class="sidebar-nav">
      <button @click="chatStore.switchBackend('kg')" :class="['nav-btn', { active: chatStore.activeNav === 'kg' }]">
        <i class="fas fa-diagram-project"></i> 知识图谱检索
      </button>
      <button @click="chatStore.switchBackend('excel_hybrid')" :class="['nav-btn', { active: chatStore.activeNav === 'excel_hybrid' }]">
        <i class="fas fa-table"></i> 表格 RAG 检索
      </button>
      <button @click="onHistory" :class="['nav-btn', { active: chatStore.activeNav === 'history' }]">
        <i class="fas fa-clock-rotate-left"></i> 问答记录
      </button>
      <button @click="onComparisons" :class="['nav-btn', { active: chatStore.activeNav === 'comparisons' }]">
        <i class="fas fa-file-csv"></i> 对比报表
      </button>
    </nav>
    <div class="sidebar-footer">
      <label class="web-toggle">
        <span>
          <i class="fas fa-globe"></i>
          允许联网兜底
        </span>
        <input v-model="chatStore.allowWebFallback" type="checkbox" />
      </label>
      <div class="cook-card">
        <span class="cook-label">当前实验页</span>
        <strong>{{ chatStore.activeStatus?.label || '正在检查索引' }}</strong>
        <small>两页会话完全独立，可同时生成答案。</small>
      </div>
      <button @click="chatStore.handleClearChat" class="danger-btn">
        <i class="fas fa-broom"></i> 清空对话
      </button>
    </div>
  </aside>
</template>

<script setup lang="ts">
import { inject } from 'vue';
import { useChatStore } from '@/stores/chat';
import { useSessionStore } from '@/stores/sessions';

const chatStore = useChatStore();
const sessionStore = useSessionStore();
const showToast = inject('showToast') as ((msg: string, type?: 'info' | 'error' | 'success') => void) | undefined;

const onHistory = async () => {
  chatStore.activeNav = 'history';
  sessionStore.showHistorySidebar = !sessionStore.showHistorySidebar;
  if (sessionStore.showHistorySidebar) {
    try {
      await sessionStore.fetchSessions(chatStore.activeBackend);
    } catch (error: any) {
      if (showToast) {
        showToast(error.message || '加载失败', 'error');
      } else {
        alert(error.message);
      }
    }
  }
};

const onComparisons = async () => {
  chatStore.activeNav = 'comparisons';
  sessionStore.showHistorySidebar = false;
  await chatStore.fetchComparisons();
};
</script>
