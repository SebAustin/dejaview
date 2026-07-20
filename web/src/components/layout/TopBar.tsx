import { Link } from "react-router-dom";
import { useConnectionStatus } from "../../lib/hooks/useConnectionStatus";
import { WordmarkIcon } from "../icons/WordmarkIcon";
import "./top-bar.css";

export function TopBar() {
  const { isLive } = useConnectionStatus();
  return (
    <header className="top-bar">
      <Link to="/" className="top-bar__brand">
        <WordmarkIcon size={24} />
        <span className="top-bar__wordmark">DejaView</span>
        <span className="top-bar__demo-badge">DEMO</span>
      </Link>
      <span className={`connection-pill connection-pill--${isLive ? "live" : "degraded"}`}>
        <span className="connection-pill__dot" aria-hidden="true" />
        {isLive ? "Live · polling every 4s" : "Degraded"}
      </span>
    </header>
  );
}
