export interface CountryBadge {
  flag: string;
  label: string;
}

export function countryCodeToFlag(countryCode?: string | null): string {
  if (!countryCode || !/^[A-Za-z]{2}$/.test(countryCode.trim())) {
    return '';
  }
  const upper = countryCode.trim().toUpperCase();
  const base = 0x1f1e6;
  return String.fromCodePoint(
    base + (upper.charCodeAt(0) - 65),
    base + (upper.charCodeAt(1) - 65)
  );
}

export function getCountryBadge(
  countryCode?: string | null,
  countryName?: string | null
): CountryBadge | null {
  const cleanName = (countryName || '').trim();
  if (!cleanName || cleanName.toLowerCase() === 'unknown') {
    return null;
  }
  return {
    flag: countryCodeToFlag(countryCode),
    label: cleanName,
  };
}
