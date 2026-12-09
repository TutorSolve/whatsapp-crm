import type { Metadata } from "next";
import "./fonts.css";
import "./globals.css";
import FetchInterceptor from "@/components/layout/FetchInterceptor";

export const metadata: Metadata = {
  title: "TutorSolve CRM",
  description: "A centralized WhatsApp CRM for support teams.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className="h-full antialiased">
      <head>
        <link rel="preload" href="/fonts/plus-jakarta-sans-latin.woff2" as="font" type="font/woff2" crossOrigin="anonymous" />
        <meta name="apple-mobile-web-app-title" content="TutorSolve" />
      </head>
      <body className="min-h-full flex flex-col">
        <FetchInterceptor />
        {children}
      </body>
    </html>
  );
}
