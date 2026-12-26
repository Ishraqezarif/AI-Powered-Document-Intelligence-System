import Logo from "./Logo";

const d = (s: number) => ({ "--d": `${s}s` }) as React.CSSProperties;

export default function AuthShell({ children }: { children: React.ReactNode }) {
  return (
    <div className="auth">
      <aside className="auth-art">
        <div className="brand"><Logo size={34} /> Document Intelligence System</div>
        <div>
          <h2>Invoices read, checked and traceable.</h2>
          <p className="lede">Upload PDFs, scans and spreadsheets. Every value points back to the page it came from, and totals that don&apos;t add up are flagged for review.</p>
        </div>
        <div className="scan" aria-hidden="true">
          <div className="sheet">
            <div className="beam" />
            <div className="sh-top"><span className="sh-title">Northwind Supplies</span><span className="f" style={d(0.5)}>INV-2041</span></div>
            <div className="kv"><span>Customer</span><span className="f" style={d(0.9)}>Harbor Foods Ltd</span></div>
            <div className="kv"><span>Date</span><span className="f" style={d(1.2)}>2026-12-26</span></div>
            <div className="rule" />
            <div className="skel" style={{ width: "88%" }} /><div className="skel" style={{ width: "64%" }} /><div className="skel" style={{ width: "76%" }} />
            <div className="rule" />
            <div className="kv"><span>Subtotal</span><span className="f" style={d(2.9)}>600.00</span></div>
            <div className="kv"><span>Tax</span><span className="f" style={d(3.2)}>0.00</span></div>
            <div className="kv"><span>Total</span><span className="f warn" style={d(3.5)}>640.00</span></div>
            <div className="stamp">Total does not match</div>
          </div>
        </div>
        <div className="foot">Demo and test data only.</div>
      </aside>
      <section className="auth-main">{children}</section>
    </div>
  );
}
