<script setup>
import { onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import { api } from "../api/index.js";
import AsyncState from "./AsyncState.vue";

const props = defineProps({ teamId: { type: String, required: true } });
const emit = defineEmits(["reviewed"]);
const applications = ref([]);
const loading = ref(false);
const error = ref("");
const reviewing = ref(null);

async function load() {
  loading.value = true;
  error.value = "";
  try {
    applications.value = await api("/teams/" + props.teamId + "/applications");
  } catch (e) {
    error.value = e.message;
  } finally {
    loading.value = false;
  }
}

async function review(application, action) {
  if (reviewing.value !== null || loading.value) return;
  reviewing.value = application.id;
  try {
    await api("/applications/" + application.id + "/transition", {
      method: "POST",
      body: { action },
    });
    ElMessage.success(
      action === "accept" ? "已通过入队申请" : "已拒绝入队申请",
    );
    emit("reviewed");
  } catch (e) {
    ElMessage.error(e.message);
  } finally {
    await load();
    reviewing.value = null;
  }
}

onMounted(load);
</script>

<template>
  <section class="panel">
    <div class="page-heading">
      <h2>待审核申请</h2>
      <el-button :disabled="loading || reviewing !== null" @click="load">
        刷新
      </el-button>
    </div>
    <AsyncState :loading="loading" :error="error" @retry="load">
      <el-empty v-if="!applications.length" description="暂无待审核申请" />
      <el-table v-else :data="applications" row-key="id">
        <el-table-column label="申请人" min-width="130">
          <template #default="{ row }">
            {{ row.applicant.display_name || row.applicant.username }}
          </template>
        </el-table-column>
        <el-table-column label="申请留言" min-width="180">
          <template #default="{ row }">{{ row.message || "无留言" }}</template>
        </el-table-column>
        <el-table-column label="申请时间" min-width="160">
          <template #default="{ row }">
            {{ new Date(row.created_at).toLocaleString() }}
          </template>
        </el-table-column>
        <el-table-column label="操作" min-width="155">
          <template #default="{ row }">
            <el-button
              type="primary"
              size="small"
              :disabled="reviewing !== null"
              @click="review(row, 'accept')"
              >通过</el-button
            >
            <el-button
              size="small"
              :disabled="reviewing !== null"
              @click="review(row, 'reject')"
              >拒绝</el-button
            >
          </template>
        </el-table-column>
      </el-table>
    </AsyncState>
  </section>
</template>
