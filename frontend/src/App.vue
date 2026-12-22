<script setup>
import { watch } from "vue";
import { useRouter } from "vue-router";
import { auth, clearSession } from "./auth.js";
import { isDemo } from "./api/index.js";
const router = useRouter();
function logout() {
  clearSession();
  router.push("/login");
}
watch(
  () => auth.token,
  (token, old) => {
    if (!token && old)
      router.replace({
        path: "/login",
        query: { redirect: router.currentRoute.value.fullPath },
      });
  },
);
</script>
<template>
  <div class="shell">
    <header>
      <router-link class="brand" to="/projects"
        ><b>CT</b> CampusTeam</router-link
      >
      <nav v-if="auth.token">
        <router-link to="/projects">项目大厅</router-link
        ><router-link to="/profile">能力画像</router-link
        ><router-link to="/invitations">收到的邀请</router-link
        ><router-link
          v-if="auth.user?.team_id"
          :to="`/teams/${auth.user.team_id}`"
          >我的团队</router-link
        >
      </nav>
      <div class="account" v-if="auth.token">
        <el-dropdown trigger="click">
          <el-button text>{{ auth.user?.display_name || "账号" }} ▾</el-button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item v-if="!isDemo" @click="router.push('/account')"
                >用户中心</el-dropdown-item
              >
              <el-dropdown-item @click="logout">切换账号</el-dropdown-item>
              <el-dropdown-item divided @click="logout"
                >退出登录</el-dropdown-item
              >
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </div>
    </header>
    <div v-if="isDemo" class="demo-banner">
      演示模式 · 数据仅保存在当前浏览器，不代表真实后端或真实推荐结果
    </div>
    <main><router-view :key="$route.path" /></main>
    <footer>CampusTeam · 发现彼此的能力，让协作发生</footer>
  </div>
</template>
