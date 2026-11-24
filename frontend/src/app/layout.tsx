import type { Metadata } from "next";
import { IBM_Plex_Sans, JetBrains_Mono } from "next/font/google";
import "./globals.css";

const APP_NAME = process.env.NEXT_PUBLIC_APP_DISPLAY_NAME || "Multi-Bot ADE";

const ibmPlexSans = IBM_Plex_Sans({
  subsets: ["latin"],
  weight: ["400", "500", "600", "700"],
  variable: "--font-ibm-plex-sans",
  display: "swap",
});

const jetbrainsMono = JetBrains_Mono({
  subsets: ["latin"],
  weight: ["400", "500", "600", "700"],
  variable: "--font-jetbrains-mono",
  display: "swap",
});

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
    <html lang="es" className={`dark ${ibmPlexSans.variable} ${jetbrainsMono.variable}`}>
      <body className="min-h-screen bg-canvas text-foreground antialiased">{children}</body>
    </html>
  );
}
