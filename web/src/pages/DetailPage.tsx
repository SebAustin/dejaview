import { useRef, useState } from "react";
import { useParams } from "react-router-dom";
import { api } from "../lib/api";
import { useAutoFocusHeading } from "../lib/hooks/useAutoFocusHeading";
import { useMediaQuery } from "../lib/hooks/useMediaQuery";
import { usePolling } from "../lib/hooks/usePolling";
import { useReportPollingStatus } from "../lib/hooks/useReportPollingStatus";
import { AbandonModal } from "../components/incident-detail/AbandonModal";
import { ActionBar } from "../components/incident-detail/ActionBar";
import { DetailHeader } from "../components/incident-detail/DetailHeader";
import { DiagnosisCard } from "../components/incident-detail/DiagnosisCard";
import { MemoryPanel } from "../components/incident-detail/MemoryPanel";
import { ReasoningTimeline } from "../components/incident-detail/ReasoningTimeline";
import { ResolveModal } from "../components/incident-detail/ResolveModal";
import { IncidentNotFound } from "../components/ui/EmptyState";
import { toPercent } from "../lib/utils/format";
import "../components/incident-detail/detail-layout.css";

const DESKTOP_QUERY = "(min-width: 1440px)";

export function DetailPage() {
  const { id } = useParams<{ id: string }>();
  const headingRef = useAutoFocusHeading<HTMLHeadingElement>();
  const isDesktop = useMediaQuery(DESKTOP_QUERY);
  const [isResolveOpen, setIsResolveOpen] = useState(false);
  const [isAbandonOpen, setIsAbandonOpen] = useState(false);
  const [isSummaryExpanded, setIsSummaryExpanded] = useState(false);
  const [isSubmittingAction, setIsSubmittingAction] = useState(false);
  const resolveButtonRef = useRef<HTMLButtonElement>(null);
  const abandonButtonRef = useRef<HTMLButtonElement>(null);

  const { data, error, refetch } = usePolling(() => {
    if (!id) return Promise.reject(new Error("Missing incident id"));
    return api.getIncident(id);
  });
  useReportPollingStatus(data, error, refetch);

  if (!id) {
    return (
      <div className="container detail">
        <p role="alert">No incident id in the URL.</p>
      </div>
    );
  }

  // A 404 is a permanent, definitive answer ("this id doesn't exist") — never conflate it with
  // a retryable connection failure (which instead drives the shared degraded banner). Checked
  // before the `!data` loading branch so a bad deep link doesn't spin forever (HARD fix).
  if (error?.status === 404) {
    return (
      <div className="container detail">
        <IncidentNotFound />
      </div>
    );
  }

  if (!data) {
    return (
      <div className="container detail" aria-busy="true">
        <p>Loading incident…</p>
      </div>
    );
  }

  const { incident, events, memory_matches: matches, diagnosis, recall_latency_ms: recallLatencyMs } = data;
  const bestMatchPercent = matches.length > 0 ? toPercent(Math.max(...matches.map((m) => m.similarity))) : null;

  async function runAction(action: () => Promise<unknown>) {
    setIsSubmittingAction(true);
    try {
      await action();
      refetch();
    } finally {
      setIsSubmittingAction(false);
    }
  }

  const memoryPanel = <MemoryPanel matches={matches} recallLatencyMs={recallLatencyMs} />;

  return (
    <div className="container detail">
      <DetailHeader incident={incident} headingRef={headingRef} />

      {!isDesktop && (
        <div className="detail__summary-bar">
          <span>
            Recalled Memories — {matches.length} match{matches.length === 1 ? "" : "es"}
            {bestMatchPercent !== null ? `, best ${bestMatchPercent}%` : ""}
          </span>
          <button
            type="button"
            className="detail__summary-toggle"
            aria-expanded={isSummaryExpanded}
            onClick={() => setIsSummaryExpanded((current) => !current)}
          >
            {isSummaryExpanded ? "Collapse ▴" : "Expand ▾"}
          </button>
        </div>
      )}
      {!isDesktop && isSummaryExpanded && memoryPanel}

      <div className="detail__grid">
        <div className="detail__main">
          <DiagnosisCard
            diagnosis={diagnosis}
            matchCount={matches.length}
            isLoading={incident.state === "diagnosing" && diagnosis === null}
          />
          <ReasoningTimeline events={events} />
        </div>
        {isDesktop && memoryPanel}
      </div>

      <ActionBar
        state={incident.state}
        hasRemediation={diagnosis !== null && diagnosis.remediation_text !== null}
        isSubmitting={isSubmittingAction}
        onAcknowledge={() => void runAction(() => api.acknowledgeIncident(id))}
        onApplyFix={() => void runAction(() => api.applySuggestedFix(id))}
        onOpenResolveModal={() => setIsResolveOpen(true)}
        onOpenAbandonModal={() => setIsAbandonOpen(true)}
        resolveButtonRef={resolveButtonRef}
        abandonButtonRef={abandonButtonRef}
      />

      {isResolveOpen && (
        <ResolveModal
          onClose={() => {
            setIsResolveOpen(false);
            resolveButtonRef.current?.focus();
          }}
          onSubmit={async (resolutionText) => {
            await api.resolveIncident(id, { resolution_text: resolutionText });
            refetch();
            setIsResolveOpen(false);
            resolveButtonRef.current?.focus();
          }}
        />
      )}

      {isAbandonOpen && (
        <AbandonModal
          onClose={() => {
            setIsAbandonOpen(false);
            abandonButtonRef.current?.focus();
          }}
          onConfirm={async (reason) => {
            await api.abandonIncident(id, { reason });
            refetch();
            setIsAbandonOpen(false);
            abandonButtonRef.current?.focus();
          }}
        />
      )}
    </div>
  );
}
