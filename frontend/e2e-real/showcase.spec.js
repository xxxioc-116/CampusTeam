import { expect, test } from "@playwright/test";

const api = "http://127.0.0.1:8001/api/v1";
const password = process.env.CAMPUS_DEMO_PASSWORD;

async function register(request, role) {
  const username = role + "_" + Date.now().toString(36);
  const response = await request.post(api + "/auth/register", {
    data: { username, password, display_name: username },
  });
  expect(response.ok()).toBeTruthy();
  return username;
}

async function login(page, username, secret = password) {
  await page.goto("/login");
  await page.getByLabel("用户名").fill(username);
  await page.getByLabel("密码", { exact: true }).fill(secret);
  await page.getByRole("button", { name: "登录", exact: true }).click();
  await expect(page).toHaveURL(/projects/);
}

test("发布招募与入队后双向聊天", async ({ page, context, request }) => {
  const leader = await register(request, "chat_lead");
  const member = await register(request, "chat_member");
  await login(page, leader);
  await page.getByRole("button", { name: "发布招募" }).click();
  const title = "招募验证 " + leader;
  await page.getByLabel("项目名称").fill(title);
  await page.getByPlaceholder("填写项目进度、岗位和分工").fill("寻找测试同学");
  await page.getByRole("button", { name: "确认发布" }).click();
  await expect(page.getByRole("heading", { name: title })).toBeVisible();
  await page.getByRole("link", { name: "我的团队" }).click();
  await expect(page).toHaveURL(/\/teams\/\d+$/);
  const teamPath = new URL(page.url()).pathname;
  const memberPage = await context.newPage();
  await login(memberPage, member);
  const token = await page.evaluate(() => sessionStorage.getItem("ct-token"));
  const memberProfile = await memberPage.evaluate(async () => {
    const token = sessionStorage.getItem("ct-token");
    return (
      await fetch("/api/v1/profiles/me", {
        headers: { Authorization: "Token " + token },
      })
    ).json();
  });
  const invitation = await request.post(api + teamPath + "/invitations", {
    headers: { Authorization: "Token " + token },
    data: { invitee_id: memberProfile.user.id, message: "加入测试团队" },
  });
  expect(invitation.status()).toBe(201);
  await memberPage.getByRole("link", { name: "收到的邀请" }).click();
  await memberPage.getByRole("button", { name: "接受并加入" }).click();
  await memberPage.getByRole("link", { name: "我的团队" }).click();
  await page.getByLabel("团队消息").fill("队长打招呼");
  await page.getByRole("button", { name: "发送" }).click();
  await expect(memberPage.getByText("队长打招呼")).toBeVisible({
    timeout: 10000,
  });
  await memberPage.getByLabel("团队消息").fill("成员已收到");
  await memberPage.getByRole("button", { name: "发送" }).click();
  await expect(page.getByText("成员已收到")).toBeVisible({ timeout: 10000 });
  await page.reload();
  await expect(page.getByText("成员已收到")).toBeVisible();
});

test("用户中心修改密码、切换账号及恢复码重置", async ({ page, request }) => {
  const username = await register(request, "recovery");
  const changed = password + "-change";
  const reset = password + "-reset";
  await login(page, username);
  await page.locator(".account button").click();
  await page.getByText("用户中心", { exact: true }).click();
  const changeForm = page.locator("form").filter({ hasText: "确认新密码" });
  await changeForm.getByLabel("当前密码").fill(password);
  await changeForm.getByLabel("新密码", { exact: true }).fill(changed);
  await changeForm.getByLabel("确认新密码").fill(changed);
  await changeForm.getByRole("button", { name: "保存新密码" }).click();
  await expect(page).toHaveURL(/login/);
  await login(page, username, changed);
  await page.locator(".account button").click();
  await page.getByText("用户中心", { exact: true }).click();
  const recoveryForm = page.locator("form").filter({ hasText: "获取恢复码" });
  await recoveryForm.getByLabel("当前密码").fill(changed);
  await recoveryForm.getByRole("button", { name: "获取恢复码" }).click();
  await expect(page.locator("code")).not.toBeEmpty();
  const recoveryCode = await page.locator("code").innerText();
  await page.locator(".account button").click();
  await page.getByText("切换账号", { exact: true }).click();
  await page.getByRole("link", { name: "忘记密码？" }).click();
  await expect(page.getByRole("heading", { name: "重置密码" })).toBeVisible();
  await page.getByLabel("用户名").fill(username);
  await page.getByLabel("恢复码").fill(recoveryCode);
  await page.getByLabel("新密码", { exact: true }).fill(reset);
  await page.getByLabel("确认新密码").fill(reset);
  await page.getByRole("button", { name: "重置密码" }).click();
  await expect(page).toHaveURL(/login/);
  await login(page, username, reset);
});
