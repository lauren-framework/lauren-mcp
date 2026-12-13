"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { BookOpen, Menu, TerminalSquare } from "lucide-react";
import { SITE } from "@/site.config";
import { Button } from "@/components/ui/button";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet";
import { DocsSidebar, type SidebarSection } from "@/components/site/docs-sidebar";

export interface MobileNavLink {
  href: string;
  label: string;
}

/** Hamburger menu with the primary links; visible below the md breakpoint. */
export function MobileNav({ links }: { links: MobileNavLink[] }) {
  const pathname = usePathname();
  const [openFor, setOpenFor] = useState<string | null>(null);
  // Derived from the current path, so navigating closes the drawer without an effect.
  const open = openFor === pathname;
  const setOpen = (next: boolean) => setOpenFor(next ? pathname : null);

  return (
    <Sheet open={open} onOpenChange={setOpen}>
      <SheetTrigger asChild>
        <Button
          variant="ghost"
          size="icon"
          className="md:hidden"
          aria-label="Open navigation menu"
        >
          <Menu className="size-5" />
        </Button>
      </SheetTrigger>
      <SheetContent side="left" className="w-72 max-w-[85vw] gap-0">
        <SheetHeader>
          <SheetTitle>{SITE.name}</SheetTitle>
          <SheetDescription className="sr-only">Site navigation</SheetDescription>
        </SheetHeader>
        <nav aria-label="Mobile main" className="flex flex-col gap-1 px-4 pb-4">
          {links.map((link) => (
            <Link
              key={link.href}
              href={link.href}
              className="hover:bg-accent rounded-md px-3 py-2.5 text-base font-medium"
            >
              {link.label}
            </Link>
          ))}
          <a
            href="/api/mcp"
            className="hover:bg-accent flex items-center gap-2 rounded-md px-3 py-2.5 text-base font-medium"
          >
            <TerminalSquare className="size-4" />
            MCP
          </a>
        </nav>
      </SheetContent>
    </Sheet>
  );
}

/** "Browse docs" drawer holding the docs sidebar; visible below the lg breakpoint. */
export function MobileDocsNav(props: {
  sections: SidebarSection[];
  version: string;
  slugsByVersion: Record<string, string[]>;
}) {
  const pathname = usePathname();
  const [openFor, setOpenFor] = useState<string | null>(null);
  // Derived from the current path, so navigating closes the drawer without an effect.
  const open = openFor === pathname;
  const setOpen = (next: boolean) => setOpenFor(next ? pathname : null);

  return (
    <div className="lg:hidden">
      <Sheet open={open} onOpenChange={setOpen}>
        <SheetTrigger asChild>
          <Button variant="outline" size="sm" className="w-full justify-start gap-2">
            <BookOpen className="size-4" />
            Browse documentation
          </Button>
        </SheetTrigger>
        <SheetContent side="left" className="w-80 max-w-[90vw] gap-0">
          <SheetHeader>
            <SheetTitle>Documentation</SheetTitle>
            <SheetDescription className="sr-only">
              Pages and version switcher
            </SheetDescription>
          </SheetHeader>
          <div className="min-h-0 flex-1 overflow-y-auto px-4 pb-6">
            <DocsSidebar {...props} mobile />
          </div>
        </SheetContent>
      </Sheet>
    </div>
  );
}
