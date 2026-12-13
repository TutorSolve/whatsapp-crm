import React from 'react';
import Image from 'next/image';

interface BrandLogoProps {
  size?: number;
  className?: string;
}

export function BrandLogo({ size = 40, className = '' }: BrandLogoProps) {
  return (
    <Image
      src="/web-app-manifest-192x192.png"
      alt="TutorSolve Logo"
      width={size}
      height={size}
      priority
      className={`rounded-full object-contain shrink-0 ${className}`.trim()}
    />
  );
}
