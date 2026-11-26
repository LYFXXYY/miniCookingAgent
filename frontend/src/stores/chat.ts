import { defineStore } from 'pinia';
import { inject } from 'vue';
import { useSessionStore } from './sessions';
import api from '@/utils/api';
import type {
  GroupedRagStep,
  Message,
  RagStep,
  RetrievalBackend,
  RetrievalBackendStatus,
} from '@/types/chat';

type ShowConfirmFn = (message: string) => Promise<boolean>;

interface ChatChannel {
  messages: Message[];
  userInput: string;
  isLoading: boolean;
  sessionId: string;
  abortController: AbortController | null;
  focusInputRequestedAt: number;
  pendingComparisonId: string | null;
}

const newChannel = (backend: RetrievalBackend): ChatChannel => ({
  messages: [],
  userInput: '',
  isLoading: false,
  sessionId: `${backend}_session_${Date.now()}_${Math.random().toString(16).slice(2, 8)}`,
  abortController: null,
  focusInputRequestedAt: 0,
  pendingComparisonId: null,
});

export const useChatStore = defineStore('chat', {
  state: () => ({
    activeBackend: 'kg' as RetrievalBackend,
    activeNav: 'kg' as RetrievalBackend | 'history' | 'comparisons',
    allowWebFallback: true,
    channels: {
      kg: newChannel('kg'),
      excel_hybrid: newChannel('excel_hybrid'),
    } as Record<RetrievalBackend, ChatChannel>,
    backendStatus: {} as Partial<Record<RetrievalBackend, RetrievalBackendStatus>>,
    comparisonResults: [] as any[],
    selectedComparisonIds: [] as string[],
  }),

  getters: {
    activeChannel(state): ChatChannel {
      return state.channels[state.activeBackend];
    },
    messages(): Message[] {
      return this.activeChannel.messages;
    },
    isLoading(): boolean {
      return this.activeChannel.isLoading;
    },
    sessionId(): string {
      return this.activeChannel.sessionId;
    },
    focusInputRequestedAt(): number {
      return this.activeChannel.focusInputRequestedAt;
    },
    activeStatus(): RetrievalBackendStatus | undefined {
      return this.backendStatus[this.activeBackend];
    },
  },

  actions: {
    switchBackend(backend: RetrievalBackend) {
      this.activeBackend = backend;
      this.activeNav = backend;
      useSessionStore().showHistorySidebar = false;
    },

    appendRagStepToGroups(prev: GroupedRagStep[], step: RagStep): GroupedRagStep[] {
      const groups = prev ? [...prev] : [];
      const groupName = step.group || null;
      if (groupName) {
        const index = groups.findIndex((group) => group.group === groupName);
        if (index >= 0) {
          groups[index] = {
            ...groups[index],
            steps: [...groups[index].steps, step],
          };
          return groups;
        }
        return [...groups, { group: groupName, label: groupName, steps: [step], collapsed: true }];
      }
      const last = groups.at(-1);
      if (last && last.group === null) {
        groups[groups.length - 1] = { ...last, steps: [...last.steps, step] };
        return groups;
      }
      return [...groups, { group: null, label: null, steps: [step], collapsed: false }];
    },

    groupRagSteps(steps: RagStep[]): GroupedRagStep[] {
      return (steps || []).reduce(
        (groups: GroupedRagStep[], step) => this.appendRagStepToGroups(groups, step),
        [],
      );
    },

    toggleStepGroup(msgIndex: number, groupIndex: number) {
      const message = this.activeChannel.messages[msgIndex];
      const group = message?._groupedSteps?.[groupIndex];
      if (group) group.collapsed = !group.collapsed;
    },

    handleNewChat() {
      const backend = this.activeBackend;
      this.channels[backend] = newChannel(backend);
      this.activeNav = backend;
      useSessionStore().showHistorySidebar = false;
    },

    async handleClearChat() {
      const showConfirm = inject('showConfirm') as ShowConfirmFn | undefined;
      if (showConfirm) {
        const ok = await showConfirm('确定要清空当前页面的对话吗？');
        if (ok) this.activeChannel.messages = [];
      } else if (confirm('确定要清空当前页面的对话吗？')) {
        this.activeChannel.messages = [];
      }
    },

    async loadSession(sessionId: string) {
      const channel = this.activeChannel;
      channel.sessionId = sessionId;
      this.activeNav = this.activeBackend;
      useSessionStore().showHistorySidebar = false;
      try {
        const response = await api.get(`/sessions/${encodeURIComponent(sessionId)}`);
        channel.messages = (response.data.messages || []).map((msg: any) => ({
          text: msg.content,
          isUser: msg.type === 'human',
          ragTrace: msg.rag_trace || null,
          tokenUsage: msg.rag_trace?.token_usage || null,
          choicePrompt: msg.rag_trace?.choice_prompt || null,
          followups: msg.rag_trace?.followups || [],
          selectedChoiceKey: null,
        }));
      } catch (error: any) {
        channel.messages = [];
        throw new Error(error.response?.data?.detail || error.message || '加载会话失败');
      }
    },

    handleStop() {
      this.activeChannel.abortController?.abort();
    },

    requestInputFocus() {
      this.activeChannel.focusInputRequestedAt = Date.now();
    },

    async fetchBackendStatus() {
      const response = await api.get('/retrieval/status');
      this.backendStatus = response.data.backends || {};
    },

    async fetchComparisons() {
      const response = await api.get('/comparisons');
      this.comparisonResults = response.data.results || [];
    },

    async exportComparisons(comparisonIds?: string[]) {
      const ids = comparisonIds ?? this.selectedComparisonIds;
      const response = await api.post(
        '/comparisons/export',
        { comparison_ids: ids },
        { responseType: 'blob' },
      );
      const url = URL.createObjectURL(response.data);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = `retrieval-comparison-${new Date().toISOString().slice(0, 19).replaceAll(':', '')}.csv`;
      anchor.click();
      URL.revokeObjectURL(url);
    },

    async deleteSelectedComparisons() {
      if (!this.selectedComparisonIds.length) return;
      await api.delete('/comparisons', {
        data: { comparison_ids: this.selectedComparisonIds },
      });
      this.selectedComparisonIds = [];
      await this.fetchComparisons();
    },

    async askWithOtherBackend(msgIndex: number) {
      const source = this.activeChannel;
      const answer = source.messages[msgIndex];
      if (!answer || answer.isUser) return;
      const question = [...source.messages.slice(0, msgIndex)]
        .reverse()
        .find((message) => message.isUser)?.text?.trim();
      if (!question) return;
      const target: RetrievalBackend = this.activeBackend === 'kg' ? 'excel_hybrid' : 'kg';
      this.channels[target].userInput = question;
      this.channels[target].pendingComparisonId =
        answer.ragTrace?.comparison_id || `cmp_${crypto.randomUUID()}`;
      this.switchBackend(target);
      await this.handleSend();
    },

    async choosePromptOption(msgIndex: number, optionKey: string) {
      const channel = this.activeChannel;
      const message = channel.messages[msgIndex];
      if (!message || message.isUser || !message.choicePrompt || message.selectedChoiceKey || channel.isLoading) return;
      const latestAssistantIndex = [...channel.messages]
        .map((item, index) => ({ item, index }))
        .reverse()
        .find(({ item }) => !item.isUser)?.index;
      if (latestAssistantIndex !== msgIndex) return;
      const option = message.choicePrompt.options.find((item) => String(item.key) === String(optionKey));
      if (!option) return;
      message.selectedChoiceKey = option.key;
      if (option.custom || (!(option.send_text || '').trim() && !option.candidate_id)) {
        this.requestInputFocus();
        return;
      }
      channel.userInput = (option.send_text || option.label || '').trim();
      await this.handleSend(
        option.candidate_id
          ? { candidate_id: option.candidate_id, choice_prompt_id: message.choicePrompt.id }
          : { choice_key: String(option.key), choice_prompt_id: message.choicePrompt.id },
      );
    },

    async refreshChoicePrompt(msgIndex: number) {
      const channel = this.activeChannel;
      const message = channel.messages[msgIndex];
      if (!message || message.isUser || !message.choicePrompt || message.selectedChoiceKey || channel.isLoading) return;
      const originalQuery = String(message.choicePrompt.pending_payload?.original_query || '').trim();
      if (!originalQuery || !message.choicePrompt.refreshable) return;
      message.selectedChoiceKey = '__refresh__';
      channel.userInput = originalQuery;
      await this.handleSend({ refresh_choice_prompt_id: message.choicePrompt.id });
    },

    async sendSuggestedFollowup(text: string) {
      if (this.activeChannel.isLoading) return;
      this.activeChannel.userInput = text;
      await this.handleSend();
    },

    async handleSend(selection?: {
      candidate_id?: string;
      choice_prompt_id?: string;
      choice_key?: string;
      refresh_choice_prompt_id?: string;
    }) {
      const backend = this.activeBackend;
      const channel = this.channels[backend];
      const sessionStore = useSessionStore();
      const text = channel.userInput.trim();
      if (!text || channel.isLoading) return;

      channel.messages.push({ text, isUser: true });
      if (channel.messages.length === 1) {
        sessionStore.sessions.unshift({
          session_id: channel.sessionId,
          title: text.length > 10 ? `${text.substring(0, 10)}...` : text,
          message_count: 1,
          updated_at: new Date().toISOString(),
          retrieval_backend: backend,
        });
      }
      channel.userInput = '';
      channel.isLoading = true;
      channel.messages.push({
        text: '',
        isUser: false,
        isThinking: true,
        ragTrace: null,
        ragSteps: [],
        _groupedSteps: [],
        tokenUsage: null,
        choicePrompt: null,
        followups: [],
        selectedChoiceKey: null,
      });
      const botMsgIdx = channel.messages.length - 1;
      const controller = new AbortController();
      channel.abortController = controller;
      const comparisonId = channel.pendingComparisonId;
      channel.pendingComparisonId = null;

      try {
        const accessToken = localStorage.getItem('accessToken');
        const response = await fetch('/chat/stream', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            ...(accessToken ? { Authorization: `Bearer ${accessToken}` } : {}),
          },
          body: JSON.stringify({
            message: text,
            session_id: channel.sessionId,
            retrieval_backend: backend,
            allow_web_fallback: this.allowWebFallback,
            comparison_id: comparisonId,
            ...(selection || {}),
          }),
          signal: controller.signal,
        });
        if (response.status === 401) {
          // The SSE path bypasses the axios interceptor, so clear and broadcast here.
          localStorage.removeItem('accessToken');
          window.dispatchEvent(new CustomEvent('unauthorized'));
          throw new Error('登录已过期，请重新登录');
        }
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const reader = response.body?.getReader();
        if (!reader) throw new Error('无法读取响应流');
        const decoder = new TextDecoder();
        let buffer = '';
        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          let eventEndIndex: number;
          while ((eventEndIndex = buffer.indexOf('\n\n')) !== -1) {
            const eventString = buffer.slice(0, eventEndIndex);
            buffer = buffer.slice(eventEndIndex + 2);
            if (!eventString.startsWith('data: ')) continue;
            const raw = eventString.slice(6);
            if (raw === '[DONE]') continue;
            try {
              const data = JSON.parse(raw);
              const bot = channel.messages[botMsgIdx];
              if (data.type === 'run.started') {
                bot.ragTrace = {
                  retrieval_backend: data.backend,
                  comparison_id: data.comparison_id,
                  allow_web_fallback: this.allowWebFallback,
                };
              } else if (data.type === 'assistant.delta') {
                bot.isThinking = false;
                bot.text += data.content;
              } else if (data.type === 'tool.started') {
                const step = {
                  label: `正在执行 ${data.tool_name}`,
                  icon: '🔎',
                  status: 'running',
                  technical_detail: data.arguments,
                };
                (bot.ragSteps ||= []).push(step);
                bot._groupedSteps = this.appendRagStepToGroups(bot._groupedSteps || [], step);
              } else if (data.type === 'tool.completed') {
                const step = {
                  label: `${data.tool_name} 已完成`,
                  icon: '✅',
                  status: 'completed',
                  technical_detail: data.result,
                };
                (bot.ragSteps ||= []).push(step);
                bot._groupedSteps = this.appendRagStepToGroups(bot._groupedSteps || [], step);
              } else if (data.type === 'card.created') {
                bot.choicePrompt = data.card || null;
              } else if (data.type === 'usage.updated') {
                const usage = data.usage || {};
                bot.tokenUsage = {
                  completion_tokens_estimated: usage.output_tokens || 0,
                  input_tokens: usage.input_tokens,
                  output_tokens: usage.output_tokens,
                  total_tokens: usage.total_tokens,
                  source: 'provider',
                  final: false,
                };
                if (bot.ragTrace) bot.ragTrace.token_usage = bot.tokenUsage;
              } else if (data.type === 'compact.started' || data.type === 'compact.completed') {
                const step = {
                  label: data.type === 'compact.started' ? '正在压缩会话上下文' : `会话压缩完成（L${data.level || 1}）`,
                  icon: '🗜️',
                  status: data.type === 'compact.started' ? 'running' : 'completed',
                };
                (bot.ragSteps ||= []).push(step);
                bot._groupedSteps = this.appendRagStepToGroups(bot._groupedSteps || [], step);
              } else if (data.type === 'run.completed') {
                bot.isThinking = false;
                if (bot.tokenUsage) bot.tokenUsage.final = true;
                if (bot.ragTrace) {
                  bot.ragTrace.comparison_id = data.comparison_id;
                  bot.ragTrace.retrieval_backend = data.backend;
                }
              } else if (data.type === 'run.error') {
                bot.isThinking = false;
                bot.text += `\n[Error: ${data.message || data.code}]`;
              }
            } catch (error) {
              console.warn('SSE parse error:', error);
            }
          }
        }
      } catch (error: any) {
        const bot = channel.messages[botMsgIdx];
        bot.isThinking = false;
        if (error.name === 'AbortError') {
          bot.text = bot.text ? `${bot.text}\n\n_(回答已被终止)_` : '(已终止回答)';
        } else {
          bot.text = `出了点问题：${error.message}`;
        }
      } finally {
        channel.isLoading = false;
        if (channel.abortController === controller) channel.abortController = null;
      }
    },
  },
});
