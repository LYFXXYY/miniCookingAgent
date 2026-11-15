<template>
  <div class="welcome-screen">
    <div class="meme-burst" aria-hidden="true">
      <span>查</span>
      <span>煮</span>
      <span>答</span>
    </div>
    <div class="big-avatar">
      <i class="fas fa-bowl-food"></i>
    </div>
    <h3>迷你烹饪问答机器人已就位</h3>
    <p>可以问菜谱、食材、做法，也可以给我菜单文件或项目路径，我会用工具查找并总结。</p>
    <div class="welcome-tags">
      <span>菜谱问答</span>
      <span>菜单文件检索</span>
      <span>联网查资料</span>
    </div>
    <div class="welcome-examples">
      <p class="welcome-examples-title">试试这样问：</p>
      <button
        v-for="example in examples"
        :key="example"
        class="welcome-example-btn"
        @click="sendExample(example)"
      >
        {{ example }}
      </button>
    </div>
  </div>
</template>

<script setup lang="ts">
import { useChatStore } from '@/stores/chat';

const chatStore = useChatStore();

const examples = [
  '红烧肉怎么做',
  '冰箱里有鸡蛋和番茄能做什么',
  '推荐一道快手菜',
  '有什么酸甜味的菜',
];

function sendExample(text: string) {
  chatStore.activeChannel.userInput = text;
  chatStore.handleSend();
}
</script>
