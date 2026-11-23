import type { Metadata } from "next";
import "./globals.css";

const APP_NAME = process.env.NEXT_PUBLIC_APP_DISPLAY_NAME || "Multi-Bot ADE";

export const metadata: Metadata = {
  title: APP_NAME,
  description: "Plataforma personal de coordinación y operación de agentes persistentes",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="es">
      <body className="min-h-screen antialiased">{children}</body>
    </html>
  );
}
