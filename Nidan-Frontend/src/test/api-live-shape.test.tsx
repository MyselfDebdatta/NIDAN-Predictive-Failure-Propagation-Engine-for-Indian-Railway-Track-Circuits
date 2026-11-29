import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { ExplanationCard } from "@/components/nidan/charts";
import { alertFixtures, modelHealthFixture, type Alert } from "@/data/fixtures";

/** Live API acceptance proof. Skipped unless a real backend base URL is injected. */
const baseUrl = String(import.meta.env["VITE_API_BASE_URL"] ?? "");

afterEach(() => cleanup());

describe.skipIf(baseUrl.length === 0)("live API shape and rendering (VITE_DATA_SOURCE=api)", () => {
  it("renders published values in existing screens without an adapter change", async () => {
    expect(import.meta.env["VITE_DATA_SOURCE"]).toBe("api");

    const alertResponse = await fetch(`${baseUrl}/v1/alerts`);
    expect(alertResponse.status).toBe(200);
    const alerts = (await alertResponse.json()) as Alert[];
    expect(Array.isArray(alerts)).toBe(true);
    expect(alerts.length).toBeGreaterThan(0);

    const expectedAlertKeys = Object.keys(alertFixtures[0] as object).sort();
    const publishedAlerts = alerts.filter(
      (alert) =>
        Number.isFinite(alert.risk?.h7d) &&
        typeof alert.risk?.h24 === "number" &&
        typeof alert.risk?.h72 === "number" &&
        typeof alert.ranking?.calibratedRisk === "number",
    );
    expect(publishedAlerts.length).toBeGreaterThan(0);
    for (const alert of publishedAlerts.slice(0, 3)) {
      expect(Object.keys(alert).sort()).toEqual(expect.arrayContaining(expectedAlertKeys));
      expect(["watch", "warning", "critical"]).toContain(alert.level);
      expect(alert.risk.h24).toBeLessThanOrEqual(alert.risk.h72);
      expect(alert.risk.h72).toBeLessThanOrEqual(alert.risk.h7d);
      expect(alert.explanation.physics.falsifier.length).toBeGreaterThan(10);
      expect(alert.explanation.model.modeSet.length).toBeGreaterThan(0);
      expect(Object.keys(alert.risk).sort()).toEqual(expect.arrayContaining(["h7d"]));
      expect(Object.keys(alert.risk)).not.toContain("h7D");
    }

    const published = publishedAlerts[0] as Alert;
    const { container } = render(<ExplanationCard alert={published} />);
    expect(screen.getByText(published.explanation.physics.headline)).toBeInTheDocument();
    expect(container.querySelectorAll("[role='tab']").length).toBeGreaterThan(0);

    const healthResponse = await fetch(`${baseUrl}/v1/models/health`);
    expect(healthResponse.status).toBe(200);
    const health = (await healthResponse.json()) as Record<string, unknown>;
    const expectedHealthKeys = Object.keys(modelHealthFixture).sort();
    expect(Object.keys(health).sort()).toEqual(expect.arrayContaining(expectedHealthKeys));
    expect(typeof health["signature"]).toBe("string");
    expect(Array.isArray(health["models"])).toBe(true);
    expect(Array.isArray(health["gates"])).toBe(true);
  });
});
