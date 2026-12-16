import React from "react";
import type { PortalKind } from "../App";

interface CampusVisualProps {
  portal: PortalKind;
}

const PORTAL_COPY: Record<
  PortalKind,
  { eyebrow: string; heading: string; description: string; items: string[] }
> = {
  STUDENT: {
    eyebrow: "CMS · Student Portal",
    heading: "Certificate Applications & Verified Downloads",
    description:
      "Submit official certificate requests, track faculty review progress in real time, and download approved digital certificates securely.",
    items: [
      "Identity verified against official academic records",
      "Dynamic request tracking and faculty feedback",
      "Template-exact PDF certificate downloads when permitted",
    ],
  },
  FACULTY: {
    eyebrow: "CMS · Faculty Portal",
    heading: "Academic Verification & Approval Workspace",
    description:
      "Inspect student certificate applications side-by-side against official master records, flag discrepancies, and manage authorized approvals.",
    items: [
      "Side-by-side Official Master Data vs Student Data view",
      "Permission-scoped request queues and review remarks",
      "Controlled student download access after issuance",
    ],
  },
  ADMIN: {
    eyebrow: "CMS · Administrator Portal",
    heading: "Centralized Certificate Governance Console",
    description:
      "Manage institutional master datasets, PDF templates, question builders, approvals, and multi-factor access security.",
    items: [
      "Encrypted Master Excel import, retention, and archival",
      "Template placeholder mapping with exact PDF font fitting",
      "Mandatory TOTP MFA and tamper-evident audit logging",
    ],
  },
};

export const CampusVisual: React.FC<CampusVisualProps> = ({ portal }) => {
  const copy = PORTAL_COPY[portal];

  return (
    <aside className="cms-login-visual" aria-label="Certificate Management System visual overview">
      <div className="cms-campus-bg" aria-hidden="true">
        <div className="cms-horizon-glow" />
        <svg
          className="cms-campus-svg"
          viewBox="0 0 900 1000"
          preserveAspectRatio="xMidYMax slice"
          xmlns="http://www.w3.org/2000/svg"
        >
          <defs>
            <linearGradient id="cmsSkyGrad" x1="0" y1="0" x2="0.2" y2="1">
              <stop offset="0%" stopColor="#08182f" />
              <stop offset="48%" stopColor="#123563" />
              <stop offset="85%" stopColor="#1d4d88" />
              <stop offset="100%" stopColor="#265d97" />
            </linearGradient>
            <linearGradient id="cmsRidgeFar" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#1c4476" stopOpacity="0.85" />
              <stop offset="100%" stopColor="#0f294d" stopOpacity="0.95" />
            </linearGradient>
            <linearGradient id="cmsRidgeMid" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#143258" stopOpacity="0.95" />
              <stop offset="100%" stopColor="#0b1f3a" />
            </linearGradient>
            <pattern id="cmsArchGrid" width="40" height="40" patternUnits="userSpaceOnUse">
              <path d="M 40 0 L 0 0 0 40" fill="none" stroke="rgba(255,255,255,0.045)" strokeWidth="1" />
            </pattern>
          </defs>

          <rect width="900" height="1000" fill="url(#cmsSkyGrad)" />
          <rect width="900" height="1000" fill="url(#cmsArchGrid)" />

          {/* Distant celestial horizon rays */}
          <circle cx="640" cy="495" r="190" fill="rgba(244, 196, 93, 0.08)" />
          <circle cx="640" cy="495" r="115" fill="rgba(244, 196, 93, 0.12)" />

          {/* Distant Foothills Silhouette */}
          <path
            d="M0 640 Q150 565 290 615 T580 580 T900 620 L900 1000 L0 1000 Z"
            fill="url(#cmsRidgeFar)"
          />
          <path
            d="M0 710 Q180 655 370 695 T720 675 T900 715 L900 1000 L0 1000 Z"
            fill="url(#cmsRidgeMid)"
          />

          {/* Original Architectural Academic Quadrangle Silhouette */}
          <g fill="#0c203b" stroke="rgba(255,255,255,0.12)" strokeWidth="1.2">
            {/* Left Academic Wing */}
            <rect x="70" y="750" width="230" height="135" rx="2" />
            <rect x="85" y="736" width="200" height="14" rx="1" fill="#112b4f" />
            {/* Right Academic Wing */}
            <rect x="600" y="750" width="230" height="135" rx="2" />
            <rect x="615" y="736" width="200" height="14" rx="1" fill="#112b4f" />
            {/* Central Main Hall & Clock Dome */}
            <rect x="300" y="705" width="300" height="180" rx="2" fill="#0f284a" />
            <polygon points="285,705 450,655 615,705" fill="#153766" />
            <rect x="412" y="618" width="76" height="40" fill="#13335e" />
            <path d="M406 618 Q450 568 494 618 Z" fill="#1b467e" />
            <line x1="450" y1="560" x2="450" y2="582" stroke="#f4c45d" strokeWidth="2.5" />
          </g>

          {/* Subtle Lit Campus Windows & Colonnade Arches */}
          <g fill="rgba(244, 196, 93, 0.48)">
            <rect x="108" y="772" width="18" height="22" rx="1" />
            <rect x="144" y="772" width="18" height="22" rx="1" />
            <rect x="180" y="772" width="18" height="22" rx="1" />
            <rect x="216" y="772" width="18" height="22" rx="1" />
            <rect x="252" y="772" width="18" height="22" rx="1" />

            <rect x="630" y="772" width="18" height="22" rx="1" />
            <rect x="666" y="772" width="18" height="22" rx="1" />
            <rect x="702" y="772" width="18" height="22" rx="1" />
            <rect x="738" y="772" width="18" height="22" rx="1" />
            <rect x="774" y="772" width="18" height="22" rx="1" />

            <rect x="332" y="732" width="22" height="28" rx="1" />
            <rect x="372" y="732" width="22" height="28" rx="1" />
            <rect x="506" y="732" width="22" height="28" rx="1" />
            <rect x="546" y="732" width="22" height="28" rx="1" />
            <circle cx="450" cy="682" r="11" fill="rgba(244, 196, 93, 0.72)" />
          </g>

          {/* Colonnade Arches along Main Pavilion */}
          <g fill="rgba(195, 217, 242, 0.16)">
            <path d="M335 885 L335 828 A16 16 0 0 1 367 828 L367 885 Z" />
            <path d="M384 885 L384 828 A16 16 0 0 1 416 828 L416 885 Z" />
            <path d="M434 885 L434 822 A16 16 0 0 1 466 822 L466 885 Z" />
            <path d="M484 885 L484 828 A16 16 0 0 1 516 828 L516 885 Z" />
            <path d="M533 885 L533 828 A16 16 0 0 1 565 828 L565 885 Z" />
          </g>

          {/* Foreground Promenade Base */}
          <rect x="0" y="885" width="900" height="115" fill="#071528" />
          <line x1="0" y1="885" x2="900" y2="885" stroke="rgba(244, 196, 93, 0.35)" strokeWidth="2" />
        </svg>
      </div>

      <div className="cms-visual-top">
        <div className="cms-visual-brand">
          <span className="cms-visual-crest-badge">
            <img src="/branding/college-crest.png" alt="Institution Crest" />
          </span>
          <div>
            <div className="cms-visual-brand-title">CMS</div>
            <div className="cms-visual-brand-sub">Certificate Management System</div>
          </div>
        </div>
      </div>

      <div className="cms-visual-overlay">
        <div className="cms-visual-eyebrow">{copy.eyebrow}</div>
        <h2 className="cms-visual-heading">{copy.heading}</h2>
        <p className="cms-visual-desc">{copy.description}</p>
        <ul className="cms-visual-specs">
          {copy.items.map((item) => (
            <li key={item}>
              <span className="cms-visual-bullet" aria-hidden="true" />
              <span>{item}</span>
            </li>
          ))}
        </ul>
      </div>
    </aside>
  );
};
