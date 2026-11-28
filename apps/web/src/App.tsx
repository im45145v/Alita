import "./App.css";

const apiBaseUrl = (
  import.meta.env.VITE_API_BASE_URL || "http://localhost:8000"
).replace(/\/+$/, "");

function App() {
  return (
    <main className="shell">
      <header className="brand">
        <div className="brand-mark" aria-hidden="true">
          A
        </div>
        <span>ALITA</span>
      </header>
      <section className="welcome" aria-labelledby="welcome-title">
        <p className="eyebrow">
          Adaptive Learning &amp; Intelligent Teaching Assistant
        </p>
        <h1 id="welcome-title">
          Assessment with evidence. Learning with purpose.
        </h1>
        <p className="intro">
          A domain-independent platform for academic project assessment and
          faculty-led vivas.
        </p>
        <div className="status-card">
          <span className="status-dot" aria-hidden="true" />
          <span>Development foundation is ready</span>
          <a href={`${apiBaseUrl}/health/ready`}>Check API health</a>
        </div>
        <p className="phase-note">
          Phase 0 foundation. Assessment workflows are not available yet.
        </p>
      </section>
      <footer>
        <span>ALITA</span>
        <span>Adaptive Learning &amp; Intelligent Teaching Assistant</span>
      </footer>
    </main>
  );
}

export default App;
