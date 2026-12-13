import { useCallback, useEffect, useState } from "react";
import "./App.css";
import { api, ApiError } from "./api";
import { Loading } from "./components/ui";
import AdminAol from "./pages/AdminAol";
import AdminAudit from "./pages/AdminAudit";
import AdminLearningGoals from "./pages/AdminLearningGoals";
import AdminOverview from "./pages/AdminOverview";
import AdminRoster from "./pages/AdminRoster";
import AiAgreement from "./pages/AiAgreement";
import AssignmentNew from "./pages/AssignmentNew";
import BlindMarking, { BlindMarkingList } from "./pages/BlindMarking";
import FacultyAssignment from "./pages/FacultyAssignment";
import FacultyHome from "./pages/FacultyHome";
import Login from "./pages/Login";
import StudentAssignment from "./pages/StudentAssignment";
import StudentHome from "./pages/StudentHome";
import ReviewQueue from "./pages/ReviewQueue";
import SetupPassword from "./pages/SetupPassword";
import SubmissionReview from "./pages/SubmissionReview";
import TwoStep from "./pages/TwoStep";
import VideoViva from "./pages/VideoViva";
import { match, navigate, useRoute } from "./router";
import type { Me } from "./types";

type NavItem = { label: string; path: string; icon: string };

const TWO_STEP_PATH = "/account/two-step";

/** Signed in (from before the requirement, or through the institution) but
 * a password sign-in would now ask this person to set up an app. */
function needsTwoStep(me: Me): boolean {
  const t = me.two_step;
  return Boolean(t && t.required && !t.enabled && t.password_sign_in);
}

function navFor(me: Me): NavItem[] {
  const items: NavItem[] = [];
  if (me.permissions.includes("assignment.manage")) {
    items.push({ label: "Assessments", path: "/", icon: "▦" });
    items.push({ label: "Review queue", path: "/review", icon: "☰" });
    items.push({ label: "Blind marking", path: "/calibration", icon: "◐" });
    items.push({
      label: "New assessment",
      path: "/assignments/new",
      icon: "+",
    });
  } else if (me.permissions.includes("submission.create_own")) {
    items.push({ label: "My projects", path: "/", icon: "▦" });
  }
  if (me.permissions.includes("analytics.institution")) {
    items.push({ label: "Institution overview", path: "/", icon: "◔" });
    items.push({
      label: "Assurance of learning",
      path: "/admin/aol",
      icon: "◎",
    });
    items.push({ label: "Audit trail", path: "/admin/audit", icon: "≣" });
  }
  if (me.permissions.includes("analytics.course")) {
    items.push({ label: "AI agreement", path: "/agreement", icon: "≈" });
  }
  if (me.permissions.includes("learning_goals.manage")) {
    items.push({
      label: "Learning goals",
      path: "/admin/learning-goals",
      icon: "◇",
    });
  }
  if (me.permissions.includes("members.manage")) {
    items.push({ label: "Import roster", path: "/admin/roster", icon: "⇪" });
  }
  items.push({
    label: "Two-step sign-in",
    path: TWO_STEP_PATH,
    icon: "⚿",
  });
  return items;
}

function Page({
  me,
  route,
  onMeChanged,
}: {
  me: Me;
  route: string;
  onMeChanged: () => void;
}) {
  const isFaculty = me.permissions.includes("assignment.manage");
  const isAdmin = me.permissions.includes("analytics.institution");
  let params: Record<string, string> | null;

  const [path, qs] = route.split("?");
  const query = new URLSearchParams(qs ?? "");
  if (route === TWO_STEP_PATH)
    return <TwoStep account={me.user.email} onChanged={onMeChanged} />;
  if (route === "/assignments/new" && isFaculty) return <AssignmentNew />;
  if (path === "/review" && isFaculty)
    return <ReviewQueue assignmentId={query.get("assignment")} />;
  const canReview = me.permissions.includes("submission.review");
  if (path === "/calibration" && canReview) return <BlindMarkingList />;
  if ((params = match("/calibration/:id", route)) && canReview)
    return <BlindMarking key={route} id={params.id} />;
  if (route === "/admin/audit" && isAdmin) return <AdminAudit />;
  if (path === "/agreement" && me.permissions.includes("analytics.course"))
    return <AiAgreement />;
  if (route === "/admin/aol" && isAdmin)
    return (
      <AdminAol canManage={me.permissions.includes("learning_goals.manage")} />
    );
  if (
    route === "/admin/learning-goals" &&
    me.permissions.includes("learning_goals.manage")
  )
    return <AdminLearningGoals />;
  if (route === "/admin/roster" && me.permissions.includes("members.manage"))
    return <AdminRoster />;
  if ((params = match("/assignments/:id", route)))
    return isFaculty || isAdmin ? (
      <FacultyAssignment
        id={params.id}
        canManage={isFaculty}
        canAccommodate={me.permissions.includes("accommodations.manage")}
      />
    ) : (
      <StudentAssignment id={params.id} />
    );
  if ((params = match("/submissions/:id", route)))
    return (
      <SubmissionReview
        key={route}
        id={params.id}
        canManage={isFaculty}
        query={query}
      />
    );
  if ((params = match("/viva/:submissionId", route)))
    return <VideoViva submissionId={params.submissionId} />;
  if (isAdmin)
    return (
      <AdminOverview canManage={me.permissions.includes("members.manage")} />
    );
  if (isFaculty) return <FacultyHome me={me} />;
  return <StudentHome me={me} />;
}

function App() {
  const [me, setMe] = useState<Me | null>(null);
  const [checked, setChecked] = useState(false);
  const route = useRoute();

  const loadMe = useCallback(async () => {
    try {
      setMe(await api<Me>("/auth/me"));
    } catch (err) {
      if (!(err instanceof ApiError) || err.status !== 401) console.error(err);
      setMe(null);
    } finally {
      setChecked(true);
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void loadMe();
  }, [loadMe]);

  // A setup link works signed in or not: it is about a different account.
  const setup = match("/setup-password/:token", route);
  if (setup && setup.token !== "done")
    return (
      <SetupPassword
        token={setup.token}
        onDone={() => {
          window.location.replace("#/");
          void loadMe();
        }}
      />
    );
  if (!checked) return <Loading label="Starting ALITA…" />;
  if (!me) return <Login onSignedIn={loadMe} />;

  const logout = async () => {
    await api("/auth/logout", { method: "POST" }).catch(() => undefined);
    setMe(null);
    navigate("/");
  };
  const nav = navFor(me);
  const initials = me.user.display_name
    .replace(/^(Prof\.|Dr\.)\s*/, "")
    .split(" ")
    .map((p) => p[0])
    .slice(0, 2)
    .join("");

  return (
    <div className="app">
      <aside className="sidebar">
        <a className="logo" href="#/">
          <span className="logo-mark">A</span>
          <span>
            <strong>ALITA</strong>
            <small>Project assessment &amp; viva</small>
          </span>
        </a>
        <div className="tenant">
          <span className="tenant-label">Institution</span>
          <strong>{me.institution.name}</strong>
        </div>
        <nav>
          {nav.map((item) => (
            <a
              key={item.path + item.label}
              href={`#${item.path}`}
              className={route.split("?")[0] === item.path ? "active" : ""}
            >
              <span className="nav-icon" aria-hidden="true">
                {item.icon}
              </span>
              {item.label}
            </a>
          ))}
        </nav>
        <div className="sidebar-foot">
          <div className="me">
            <span className="avatar">{initials}</span>
            <span>
              <strong>{me.user.display_name}</strong>
              <small>{me.role_labels.join(", ")}</small>
            </span>
          </div>
          <button className="btn btn-ghost btn-sm" onClick={logout}>
            Sign out
          </button>
        </div>
      </aside>
      <main className="content">
        {needsTwoStep(me) && route !== TWO_STEP_PATH && (
          <div className="alert alert-warn" role="status">
            Two-step sign-in is required for your role.{" "}
            <a href={`#${TWO_STEP_PATH}`}>Set it up now</a>. Your next sign-in
            with a password will ask for it.
          </div>
        )}
        <Page me={me} route={route} onMeChanged={loadMe} />
      </main>
    </div>
  );
}

export default App;
