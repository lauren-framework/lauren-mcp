"use client";

/**
 * Transport surface board.
 *
 * Adapted from CPNUI's `service-status-board` (component-nexus, category
 * developer-tools), restyled to the site's dark token set: the original hardcodes
 * violet/light classes, which do not survive the theme. The shape — name, endpoint,
 * latency, status badge — is kept because it reads well for "what is mounted where".
 */
import { Activity, CheckCircle2 } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

export interface TransportRow {
  id: string;
  name: string;
  endpoint: string;
  status: "Operational";
  latency: string;
}

export function TransportStatusBoard({ transports }: { transports: TransportRow[] }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base">
          <Activity className="text-primary size-4" />
          Mounted transports
        </CardTitle>
      </CardHeader>
      <CardContent>
        <ul className="grid gap-2 sm:grid-cols-2">
          {transports.map((transport) => (
            <li key={transport.id} className="border-border rounded-lg border p-3">
              <div className="flex items-center justify-between gap-2">
                <strong className="text-sm">{transport.name}</strong>
                <Badge variant="secondary" className="gap-1">
                  <CheckCircle2 className="size-3" />
                  {transport.status}
                </Badge>
              </div>
              <div className="text-muted-foreground mt-2 flex justify-between gap-2 text-xs">
                <code className="truncate">{transport.endpoint}</code>
                <span>{transport.latency}</span>
              </div>
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}
