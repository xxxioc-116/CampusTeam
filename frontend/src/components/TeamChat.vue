<script setup>
import { nextTick, onMounted, onUnmounted, ref } from "vue";
import { api } from "../api/index.js";

const props = defineProps({ teamId: { type: String, required: true } });
const chatPath = () => "/teams/" + props.teamId + "/chat";
const messages = ref([]);
const timeline = ref(null);
const draft = ref("");
const error = ref("");
const sending = ref(false);
let poll;
let request;

async function refresh() {
  request?.abort();
  request = new AbortController();
  try {
    const latest = await api(chatPath(), { signal: request.signal });
    const list = timeline.value;
    const follow =
      !list || list.scrollHeight - list.scrollTop - list.clientHeight < 40;
    messages.value = latest;
    error.value = "";
    if (follow) await scrollToLatest();
  } catch (e) {
    if (e.name !== "AbortError") error.value = e.message;
  }
}

async function scrollToLatest() {
  await nextTick();
  const list = timeline.value;
  if (list) list.scrollTop = list.scrollHeight;
}

async function send() {
  const body = draft.value.trim();
  if (!body || sending.value) return;
  sending.value = true;
  try {
    const message = await api(chatPath(), { method: "POST", body: { body } });
    if (!messages.value.some((item) => item.id === message.id))
      messages.value.push(message);
    draft.value = "";
    await refresh();
    await scrollToLatest();
  } catch (e) {
    error.value = e.message;
  } finally {
    sending.value = false;
  }
}
onMounted(() => {
  void refresh();
  poll = setInterval(() => {
    if (!sending.value) void refresh();
  }, 3000);
});
onUnmounted(() => {
  clearInterval(poll);
  request?.abort();
});
</script>

<template>
  <section class="panel chat">
    <p v-if="error" role="alert">{{ error }}</p>
    <div ref="timeline" class="chat-timeline">
      <p v-if="!messages.length && !error" class="muted chat-empty">
        暂无消息，发一条消息开始交流。
      </p>
      <ol v-else class="chat-list" aria-label="最近 50 条消息">
        <li v-for="message in messages" :key="message.id">
          <strong>{{ message.sender_name }}</strong>
          <time :datetime="message.created_at">{{
            new Date(message.created_at).toLocaleString()
          }}</time>
          <p>{{ message.body }}</p>
        </li>
      </ol>
    </div>
    <form @submit.prevent="send">
      <el-input
        v-model="draft"
        type="textarea"
        :rows="2"
        maxlength="1000"
        aria-label="团队消息"
        placeholder="输入团队消息"
        :disabled="sending"
      />
      <el-button
        native-type="submit"
        type="primary"
        :loading="sending"
        :disabled="!draft.trim()"
        >发送</el-button
      >
    </form>
  </section>
</template>

<style scoped>
.chat {
  display: grid;
  gap: 16px;
  margin-bottom: 20px;
}
.chat-timeline {
  height: clamp(290px, 52vh, 680px);
  overflow-y: auto;
  background: #f4f7f5;
  border: 1px solid #dce8e2;
  border-radius: 10px;
  padding: 16px;
}
.chat-empty {
  text-align: center;
  margin: 40px 0;
}
.chat-list {
  list-style: none;
  display: grid;
  gap: 12px;
  margin: 0;
  padding: 0;
}
.chat-list li {
  background: #fff;
  border-radius: 8px;
  padding: 12px 14px;
}
.chat-list p {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  margin: 6px 0 0;
}
time {
  margin-left: 12px;
  font-size: 0.85rem;
  color: #526963;
}
form button {
  display: block;
  margin: 10px 0 0 auto;
}
</style>
