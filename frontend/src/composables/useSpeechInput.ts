import { computed, nextTick, ref, type Ref } from 'vue';
import { useChatStore } from '@/stores/chat';
import type { RetrievalBackend } from '@/types/chat';

type SpeechPhase = 'idle' | 'connecting' | 'recording' | 'finalizing';

interface CapturedInput {
  channel: ReturnType<typeof useChatStore>['channels'][RetrievalBackend];
  originalText: string;
  selectionStart: number;
  selectionEnd: number;
}

const NON_RETRYABLE_CODES = new Set([
  'asr_not_configured',
  'asr_busy',
  'invalid_client',
  'upstream_rejected',
  'recognition_failed',
]);

const getClientId = () => {
  const storageKey = 'minicook-asr-client-id';
  try {
    const existing = localStorage.getItem(storageKey);
    if (existing) return existing;
    const created = `browser_${crypto.randomUUID().replaceAll('-', '')}`;
    localStorage.setItem(storageKey, created);
    return created;
  } catch {
    return `browser_${crypto.randomUUID().replaceAll('-', '')}`;
  }
};

const socketUrl = () => {
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  const token = localStorage.getItem('accessToken') || '';
  return (
    `${protocol}//${window.location.host}/asr/ws` +
    `?client_id=${encodeURIComponent(getClientId())}&token=${encodeURIComponent(token)}`
  );
};

const downsampleToPcm16 = (input: Float32Array, inputRate: number): ArrayBuffer => {
  const outputRate = 16000;
  const ratio = inputRate / outputRate;
  const outputLength = Math.max(1, Math.round(input.length / ratio));
  const pcm = new Int16Array(outputLength);
  for (let outputIndex = 0; outputIndex < outputLength; outputIndex += 1) {
    const start = Math.floor(outputIndex * ratio);
    const end = Math.min(input.length, Math.floor((outputIndex + 1) * ratio));
    let total = 0;
    for (let inputIndex = start; inputIndex < Math.max(start + 1, end); inputIndex += 1) {
      total += input[Math.min(inputIndex, input.length - 1)] || 0;
    }
    const sample = Math.max(-1, Math.min(1, total / Math.max(1, end - start)));
    pcm[outputIndex] = sample < 0 ? sample * 0x8000 : sample * 0x7fff;
  }
  return pcm.buffer;
};

export const useSpeechInput = (textareaRef: Ref<HTMLTextAreaElement | null>) => {
  const chatStore = useChatStore();
  const phase = ref<SpeechPhase>('idle');
  const statusMessage = ref('');
  const errorMessage = ref('');
  const isActive = computed(() => phase.value !== 'idle');
  const isRecording = computed(() => phase.value === 'recording');

  let captured: CapturedInput | null = null;
  let socket: WebSocket | null = null;
  let mediaStream: MediaStream | null = null;
  let audioContext: AudioContext | null = null;
  let audioSource: MediaStreamAudioSourceNode | null = null;
  let processor: ScriptProcessorNode | null = null;
  let silentGain: GainNode | null = null;
  let durationTimer: number | null = null;
  let finalizeTimer: number | null = null;
  let expectedClose = false;
  let reconnectCount = 0;
  let segmentPrefix = '';
  let currentTranscript = '';
  let finalReceived = false;
  let maxDurationSeconds = 60;

  const applyTranscript = (text: string) => {
    if (!captured) return;
    const before = captured.originalText.slice(0, captured.selectionStart);
    const after = captured.originalText.slice(captured.selectionEnd);
    captured.channel.userInput = `${before}${text}${after}`;
    currentTranscript = text;
    nextTick(() => {
      const cursor = before.length + text.length;
      textareaRef.value?.setSelectionRange(cursor, cursor);
    });
  };

  const stopAudioCapture = async () => {
    if (processor) {
      processor.onaudioprocess = null;
      processor.disconnect();
    }
    audioSource?.disconnect();
    silentGain?.disconnect();
    mediaStream?.getTracks().forEach((track) => track.stop());
    if (audioContext && audioContext.state !== 'closed') {
      await audioContext.close().catch(() => undefined);
    }
    processor = null;
    audioSource = null;
    silentGain = null;
    mediaStream = null;
    audioContext = null;
    if (durationTimer !== null) window.clearTimeout(durationTimer);
    durationTimer = null;
  };

  const closeSocket = () => {
    expectedClose = true;
    if (socket && socket.readyState <= WebSocket.OPEN) socket.close(1000, 'client cleanup');
    socket = null;
  };

  const resetState = () => {
    if (finalizeTimer !== null) window.clearTimeout(finalizeTimer);
    finalizeTimer = null;
    phase.value = 'idle';
    captured = null;
    segmentPrefix = '';
    currentTranscript = '';
    finalReceived = false;
    reconnectCount = 0;
  };

  const finishSuccessfully = async () => {
    await stopAudioCapture();
    closeSocket();
    statusMessage.value = finalReceived ? '语音识别完成，可修改后发送' : '未识别到有效语音';
    resetState();
    await nextTick();
    textareaRef.value?.focus();
  };

  const fail = async (message: string) => {
    if (captured) captured.channel.userInput = captured.originalText;
    errorMessage.value = message;
    statusMessage.value = '';
    await stopAudioCapture();
    closeSocket();
    resetState();
    await nextTick();
    textareaRef.value?.focus();
  };

  const handleServerEvent = async (event: any) => {
    if (event.type === 'transcript.partial') {
      applyTranscript(`${segmentPrefix}${String(event.text || '')}`);
    } else if (event.type === 'transcript.final') {
      finalReceived = true;
      applyTranscript(`${segmentPrefix}${String(event.text || '')}`);
    } else if (event.type === 'session.limit') {
      const seconds = Math.max(1, Number(event.seconds) || maxDurationSeconds);
      statusMessage.value = `已达到 ${seconds} 秒上限，正在完成识别…`;
      phase.value = 'finalizing';
      await stopAudioCapture();
    } else if (event.type === 'session.completed') {
      await finishSuccessfully();
    }
  };

  const openSocket = (): Promise<void> => new Promise((resolve, reject) => {
    expectedClose = false;
    let ready = false;
    const activeSocket = new WebSocket(socketUrl());
    activeSocket.binaryType = 'arraybuffer';
    socket = activeSocket;

    activeSocket.onmessage = (message) => {
      let event: any;
      try {
        event = JSON.parse(String(message.data));
      } catch {
        return;
      }
      if (event.type === 'session.ready') {
        maxDurationSeconds = Math.max(1, Number(event.max_duration_seconds) || 60);
        ready = true;
        resolve();
        return;
      }
      if (event.type === 'error') {
        const error = new Error(String(event.message || '语音识别失败，请重试')) as Error & { code?: string };
        error.code = String(event.code || 'asr_error');
        if (!ready) reject(error);
        else if (NON_RETRYABLE_CODES.has(error.code)) void fail(error.message);
        return;
      }
      void handleServerEvent(event);
    };
    activeSocket.onerror = () => {
      if (!ready) reject(new Error('无法连接语音识别服务'));
    };
    activeSocket.onclose = () => {
      if (!ready) {
        reject(new Error('无法连接语音识别服务'));
        return;
      }
      if (!expectedClose && phase.value === 'recording') void reconnect();
      else if (!expectedClose && phase.value === 'finalizing') {
        if (finalReceived) void finishSuccessfully();
        else void fail('语音识别连接中断，请重试');
      }
    };
  });

  const reconnect = async () => {
    if (reconnectCount >= 1 || phase.value !== 'recording') {
      await fail('语音识别连接中断，请重试');
      return;
    }
    reconnectCount += 1;
    segmentPrefix = currentTranscript;
    statusMessage.value = '语音连接中断，正在重连…';
    try {
      await openSocket();
      statusMessage.value = '正在听，请继续说话…';
    } catch (error: any) {
      await fail(error?.message || '语音识别连接中断，请重试');
    }
  };

  const beginAudioCapture = async () => {
    if (!mediaStream) throw new Error('未找到可用麦克风');
    if (!audioContext) {
      audioContext = new AudioContext();
      await audioContext.resume();
    }
    audioSource = audioContext.createMediaStreamSource(mediaStream);
    processor = audioContext.createScriptProcessor(4096, 1, 1);
    silentGain = audioContext.createGain();
    silentGain.gain.value = 0;
    processor.onaudioprocess = (event) => {
      if (phase.value !== 'recording' || !socket || socket.readyState !== WebSocket.OPEN || !audioContext) return;
      const samples = event.inputBuffer.getChannelData(0);
      socket.send(downsampleToPcm16(samples, audioContext.sampleRate));
    };
    audioSource.connect(processor);
    processor.connect(silentGain);
    silentGain.connect(audioContext.destination);
  };

  const start = async () => {
    if (isActive.value) return;
    errorMessage.value = '';
    statusMessage.value = '';
    if (!window.isSecureContext) {
      errorMessage.value = '公网语音输入必须使用 HTTPS 访问';
      return;
    }
    if (!navigator.mediaDevices?.getUserMedia) {
      errorMessage.value = '当前浏览器不支持麦克风录音';
      return;
    }

    const channel = chatStore.activeChannel;
    const textarea = textareaRef.value;
    captured = {
      channel,
      originalText: channel.userInput,
      selectionStart: textarea?.selectionStart ?? channel.userInput.length,
      selectionEnd: textarea?.selectionEnd ?? channel.userInput.length,
    };
    phase.value = 'connecting';
    statusMessage.value = '正在连接语音识别服务…';
    reconnectCount = 0;
    segmentPrefix = '';
    currentTranscript = '';
    finalReceived = false;

    try {
      audioContext = new AudioContext();
      await audioContext.resume();
      mediaStream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
        video: false,
      });
      await openSocket();
      phase.value = 'recording';
      statusMessage.value = '正在听，再点一次麦克风结束';
      await beginAudioCapture();
      durationTimer = window.setTimeout(() => {
        statusMessage.value = `已达到 ${maxDurationSeconds} 秒上限，正在完成识别…`;
        void stop();
      }, maxDurationSeconds * 1000);
    } catch (error: any) {
      const name = String(error?.name || '');
      const message = name === 'NotAllowedError'
        ? '请在浏览器中允许麦克风权限'
        : name === 'NotFoundError'
          ? '未找到可用麦克风'
          : String(error?.message || '语音识别启动失败，请重试');
      await fail(message);
    }
  };

  const stop = async () => {
    if (phase.value === 'connecting') {
      await cancel();
      return;
    }
    if (phase.value !== 'recording') return;
    phase.value = 'finalizing';
    statusMessage.value = '正在完成语音识别…';
    await stopAudioCapture();
    if (!socket || socket.readyState !== WebSocket.OPEN) {
      await fail('语音识别连接中断，请重试');
      return;
    }
    socket.send(JSON.stringify({ type: 'stop' }));
    finalizeTimer = window.setTimeout(() => {
      if (finalReceived) void finishSuccessfully();
      else void fail('语音识别超时，请重试');
    }, 25_000);
  };

  const cancel = async () => {
    if (!isActive.value) return;
    if (captured) captured.channel.userInput = captured.originalText;
    await stopAudioCapture();
    if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: 'cancel' }));
    closeSocket();
    statusMessage.value = '已取消语音输入';
    errorMessage.value = '';
    resetState();
  };

  const toggle = () => (isActive.value ? stop() : start());

  return {
    phase,
    isActive,
    isRecording,
    statusMessage,
    errorMessage,
    toggle,
    cancel,
  };
};
