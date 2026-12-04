import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Mantis: what hospitals actually charge",
  description: "Compare negotiated hospital prices from public price transparency files.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
