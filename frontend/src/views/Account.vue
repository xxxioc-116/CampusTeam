<script setup>
import { computed, reactive, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { auth, clearSession } from "../auth.js";
import { api } from "../api/index.js";

const route = useRoute();
const router = useRouter();
const resetting = computed(() => route.path === "/forgot-password");
const form = reactive({
  username: "",
  current: "",
  code: "",
  password: "",
  confirm: "",
});
const recoveryPassword = ref("");
const recoveryCode = ref("");
const busy = ref(false);
const error = ref("");
const recoveryError = ref("");

async function save() {
  if (busy.value) return;
  error.value = "";
  if (form.password !== form.confirm) {
    error.value = "两次输入的新密码不一致。";
    return;
  }
  busy.value = true;
  try {
    const proof = resetting.value
      ? { username: form.username.trim(), recovery_code: form.code.trim() }
      : { current_password: form.current };
    await api(
      resetting.value ? "/auth/password/reset" : "/auth/password/change",
      {
        method: "POST",
        body: { ...proof, new_password: form.password },
      },
    );
    clearSession();
    await router.replace("/login");
    ElMessage.success("密码已更新，请用新密码登录。");
  } catch (e) {
    error.value = e.message;
  } finally {
    busy.value = false;
  }
}

async function createCode() {
  if (busy.value) return;
  recoveryError.value = "";
  recoveryCode.value = "";
  busy.value = true;
  try {
    const result = await api("/auth/password/recovery-code", {
      method: "POST",
      body: { current_password: recoveryPassword.value },
    });
    recoveryCode.value = result.recovery_code;
  } catch (e) {
    recoveryError.value = e.message;
  } finally {
    recoveryPassword.value = "";
    busy.value = false;
  }
}
</script>

<template>
  <div class="account-settings">
    <section class="panel auth-card">
      <h1>{{ resetting ? "重置密码" : "用户中心" }}</h1>
      <p v-if="resetting">
        使用事先保存的恢复码设置新密码。没有可用恢复码时，请联系 CampusTeam
        管理员重置。
      </p>
      <p v-else>当前账号 {{ auth.user?.username }}</p>
      <h2 v-if="!resetting">修改密码</h2>
      <form @submit.prevent="save">
        <template v-if="resetting">
          <label
            >用户名<input
              v-model="form.username"
              required
              maxlength="150"
              autocomplete="username"
          /></label>
          <label
            >恢复码<input
              v-model="form.code"
              required
              maxlength="128"
              autocomplete="off"
          /></label>
        </template>
        <label v-else
          >当前密码<input
            v-model="form.current"
            type="password"
            required
            maxlength="256"
            autocomplete="current-password"
        /></label>
        <label
          >新密码<input
            v-model="form.password"
            type="password"
            required
            minlength="8"
            maxlength="256"
            autocomplete="new-password"
        /></label>
        <label
          >确认新密码<input
            v-model="form.confirm"
            type="password"
            required
            minlength="8"
            maxlength="256"
            autocomplete="new-password"
        /></label>
        <p v-if="error" role="alert" class="error">{{ error }}</p>
        <el-button native-type="submit" type="primary" :disabled="busy">{{
          resetting ? "重置密码" : "保存新密码"
        }}</el-button>
      </form>
      <p v-if="resetting"><router-link to="/login">返回登录</router-link></p>
    </section>
    <section v-if="!resetting" class="panel auth-card">
      <h2>密码恢复码</h2>
      <p>
        用当前密码领取恢复码后，请保存在安全的地方。恢复码默认有效 3
        天，设置新密码后失效。
      </p>
      <form @submit.prevent="createCode">
        <label
          >当前密码<input
            v-model="recoveryPassword"
            type="password"
            required
            maxlength="256"
            autocomplete="current-password"
        /></label>
        <p v-if="recoveryError" role="alert" class="error">
          {{ recoveryError }}
        </p>
        <el-button native-type="submit" :disabled="busy">获取恢复码</el-button>
      </form>
      <p v-if="recoveryCode">
        <strong>恢复码</strong> <code>{{ recoveryCode }}</code>
      </p>
    </section>
  </div>
</template>

<style scoped>
.account-settings {
  max-width: 580px;
  margin: 0 auto;
  display: grid;
  gap: 20px;
}
code {
  overflow-wrap: anywhere;
  user-select: all;
}
</style>
