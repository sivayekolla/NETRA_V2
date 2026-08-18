import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "NETRA ICCC",
  description: "Integrated Command and Control Centre — NETRA-3",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
