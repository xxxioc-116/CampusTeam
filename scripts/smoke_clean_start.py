#!/usr/bin/env python3
"""Clean-start backend smoke test for CampusTeam (Issue #56).

Calls the REAL running HTTP backend with Python's standard library only
(urllib, no requests / no Django test client / no mock). Verifies the full
acceptance chain from a fresh database:

    health -> register (2 students) -> login -> profile -> create project
    -> configure team requirement -> apply -> approve (leader)
    -> register candidate -> recommend -> pick SAME candidate from results
    -> invite that candidate -> accept invitation (invitee)
    -> re-read team members and assert candidate joined the target team
    -> ordinary user CANNOT read admin analytics (403)
    -> admin CAN read admin analytics (200) + audit logs (200)

Usage:
    python scripts/smoke_clean_start.py \
        --base-url http://127.0.0.1:8000/api/v1 \
        --admin-user rec_admin --admin-password <the CAMPUS_DEMO_PASSWORD>

Exit code 0 = all checks passed; non-zero = the first failed check.
All test users are randomly suffixed so repeated runs never collide with
seeded demo data. No secrets are hardcoded or written to disk.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

BASE = "http://127.0.0.1:8000/api/v1"
PASSWORD = "Smoke-#56-" + str(int(time.time())) + "-xT9"  # >=8 chars, random per run


class SmokeError(RuntimeError):
    pass


@dataclass
class Resp:
    status: int
    body: dict | list | None


def call(method: str, path: str, *, token: str | None = None, data: dict | None = None,
         expect: int | None = None, label: str = "") -> Resp:
    url = BASE + path
    payload = json.dumps(data).encode("utf-8") if data is not None else None
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if token:
        headers["Authorization"] = "Token " + token
    req = urllib.request.Request(url, data=payload, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            raw = r.read().decode("utf-8")
            status = r.status
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8")
        status = e.code
    except urllib.error.URLError as e:
        raise SmokeError(f"[{label or method + ' ' + path}] cannot reach backend: {e}") from e
    try:
        body = json.loads(raw) if raw else None
    except json.JSONDecodeError:
        body = {"_raw": raw[:300]}
    tag = label or f"{method} {path}"
    print(f"  {tag}: HTTP {status}")
    if expect is not None and status != expect:
        raise SmokeError(f"[{tag}] expected HTTP {expect}, got {status}; body={body}")
    return Resp(status=status, body=body)


def ok(resp: Resp, condition: bool, message: str) -> None:
    if not condition:
        raise SmokeError(f"assertion failed: {message}; body={resp.body}")


def main() -> int:
    global BASE
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--base-url", default=BASE)
    p.add_argument("--admin-user", default="rec_admin")
    p.add_argument("--admin-password", required=True,
                   help="Password of the seeded admin account (CAMPUS_DEMO_PASSWORD).")
    args = p.parse_args()
    BASE = args.base_url.rstrip("/")

    suffix = str(int(time.time()))
    leader_name = f"smoke_leader_{suffix}"
    student_name = f"smoke_student_{suffix}"

    print("== CampusTeam clean-start backend smoke (Issue #56) ==")
    print(f"target: {BASE}")

    # 1. health
    r = call("GET", "/health", expect=200, label="health")
    ok(r, isinstance(r.body, dict) and r.body.get("status") == "ok", "health status ok")

    # 2. register two ordinary students
    for name in (leader_name, student_name):
        call("POST", "/auth/register", data={
            "username": name, "password": PASSWORD, "display_name": name,
        }, expect=201, label=f"register {name}")

    # 3. login both
    leader = call("POST", "/auth/login", data={
        "username": leader_name, "password": PASSWORD,
    }, expect=200, label="login leader")
    student = call("POST", "/auth/login", data={
        "username": student_name, "password": PASSWORD,
    }, expect=200, label="login student")
    leader_token = leader.body["token"]
    student_token = student.body["token"]
    leader_id = leader.body["user"]["id"]
    student_id = student.body["user"]["id"]

    # 4. both complete their profiles (real persistence)
    for token, abilities in ((leader_token, [80, 20, 40, 70, 60]),
                             (student_token, [70, 95, 80, 70, 60])):
        call("PATCH", "/profiles/me", token=token, data={
            "abilities": abilities,
            "skills": ["Python"],
            "goal": "干净环境冒烟",
            "availability": [{"day": 1, "start": "18:00", "end": "21:00"}],
        }, expect=200, label="patch profile")

    # 5. leader creates a project (auto becomes team leader)
    created = call("POST", "/projects", token=leader_token, data={
        "title": f"冒烟项目-{suffix}",
        "description": "Issue #56 干净环境启动冒烟",
        "project_type": "course",
        "max_members": 5,
    }, expect=201, label="create project")
    project_id = created.body["id"]

    me = call("GET", "/profiles/me", token=leader_token, expect=200, label="get my profile")
    team_id = me.body["user"]["team_id"]
    ok(me, bool(team_id), "creator has team_id")

    # 6. configure team recommendation requirement
    call("PATCH", f"/teams/{team_id}/recommendation-requirements", token=leader_token, data={
        "abilities": [80, 80, 70, 70, 60],
        "skills": ["Python"],
        "goal": "干净环境冒烟",
        "availability": [{"day": 1, "start": "18:00", "end": "21:00"}],
    }, expect=200, label="configure team requirement")

    # 7. ordinary user CANNOT read admin analytics (permission boundary)
    denied = call("GET", "/admin/analytics", token=student_token,
                  expect=403, label="ordinary user -> admin analytics (expect 403)")
    ok(denied, True, "student denied admin analytics")

    # 8. student applies to the project
    applied = call("POST", f"/projects/{project_id}/applications", token=student_token,
                   data={"message": "申请加入冒烟团队"}, expect=201, label="apply to project")
    application_id = applied.body["id"]

    # 9. leader approves the application -> student joins team
    call("POST", f"/applications/{application_id}/transition", token=leader_token,
         data={"action": "accept"}, expect=200, label="leader accepts application")

    # 10. register the candidate FIRST so it is a real entry in the recommendation pool
    candidate_name = f"smoke_candidate_{suffix}"
    call("POST", "/auth/register", data={
        "username": candidate_name, "password": PASSWORD, "display_name": candidate_name,
    }, expect=201, label="register candidate")
    candidate_login = call("POST", "/auth/login", data={
        "username": candidate_name, "password": PASSWORD,
    }, expect=200, label="login candidate")
    candidate_token = candidate_login.body["token"]
    candidate_id = candidate_login.body["user"]["id"]
    call("PATCH", "/profiles/me", token=candidate_token, data={
        "abilities": [100, 100, 80, 75, 70], "skills": ["Python", "Django"],
        "goal": "干净环境冒烟",
        "availability": [{"day": 1, "start": "18:00", "end": "21:00"}],
    }, expect=200, label="patch candidate profile")

    # 11. recommendation: assert a REAL scored result and pick the SAME candidate from it
    rec = call("GET", f"/teams/{team_id}/recommendations?top_k=50", token=leader_token,
               expect=200, label="recommendation")
    ok(rec, isinstance(rec.body, dict) and isinstance(rec.body.get("results"), list),
       "recommendation results is a list")
    rows = rec.body["results"]
    ok(rec, len(rows) >= 1, "recommendation returns non-empty results")
    matched = [row for row in rows if row.get("id") == candidate_id]
    ok(rec, len(matched) == 1,
       f"prepared candidate {candidate_id} appears in real recommendation results")
    recommended_id = matched[0]["id"]
    ok(rec, recommended_id == candidate_id,
       "invitee picked from recommendation is the prepared candidate")
    ok(rec, all(k in matched[0] for k in ("scores", "contributions", "reasons", "risks")),
       "recommendation row carries real scores/contributions/reasons")

    # 12. leader invites the candidate taken from the recommendation response
    invited = call("POST", f"/teams/{team_id}/invitations", token=leader_token,
                   data={"invitee_id": recommended_id, "message": "冒烟邀请（来自推荐结果）"},
                   expect=201, label="invite recommended candidate")
    invitation_id = invited.body["id"]

    inbox = call("GET", "/invitations", token=candidate_token, expect=200, label="invitation inbox")
    ok(inbox, isinstance(inbox.body, list) and any(i.get("id") == invitation_id for i in inbox.body),
       "invitation visible in candidate inbox")

    call("POST", f"/invitations/{invitation_id}/transition", token=candidate_token,
         data={"action": "accept"}, expect=200, label="candidate accepts invitation")

    # 13. re-read team members: the recommended candidate actually JOINED the target team
    matrix = call("GET", f"/teams/{team_id}/capability-matrix", token=leader_token,
                  expect=200, label="team matrix after accept")
    member_ids = [m.get("id") for m in matrix.body["members"]] if isinstance(matrix.body, dict) and isinstance(
        matrix.body.get("members"), list) else []
    ok(matrix, recommended_id in member_ids,
       f"recommended candidate {recommended_id} is now a member of team {team_id}")

    # 14. admin CAN read analytics + audit logs
    admin_login = call("POST", "/auth/login", data={
        "username": args.admin_user, "password": args.admin_password,
    }, expect=200, label="login seeded admin")
    admin_token = admin_login.body["token"]
    stats = call("GET", "/admin/analytics", token=admin_token, expect=200, label="admin analytics")
    ok(stats, isinstance(stats.body, dict) and "overview" in stats.body,
       "admin analytics has overview")
    ok(stats, stats.body["overview"].get("projects", 0) >= 1, "analytics sees >=1 project")
    call("GET", "/admin/audit-logs?page_size=5", token=admin_token,
         expect=200, label="admin audit logs")

    print("\n== SMOKE PASSED: all acceptance checks succeeded ==")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SmokeError as exc:
        print(f"\n== SMOKE FAILED: {exc} ==", file=sys.stderr)
        sys.exit(1)
