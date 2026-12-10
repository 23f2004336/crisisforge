import { Badge } from "./Badge";

export const SYNTHETIC_FALLBACK_LABEL =
  "SYNTHETIC screening scenario. Not a forecast, not calibrated to any storm, not authoritative.";

/**
 * The label shown over the map whenever the synthetic water stage is drawn. It has no close button and no prop that
 * hides it, it sits outside the (collapsible) legend, and MapView draws the synthetic layer only together with it.
 */
export function SyntheticBanner({ label, stage }: { label?: string; stage: number }) {
  return (
    <div className="synthetic-banner" role="status" aria-live="polite">
      <Badge p="SYNTHETIC" />
      <strong>Synthetic water stage {stage.toFixed(1)} m</strong>
      <span>{label || SYNTHETIC_FALLBACK_LABEL}</span>
    </div>
  );
}
