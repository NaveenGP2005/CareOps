import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "CareOps — Hospital Infrastructure SRE Control Plane",
  description: "Deterministic non-clinical MEP reliability dashboard (SYNTHETIC_TWIN).",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body className="min-h-screen antialiased">{children}</body>
    </html>
  );
}

