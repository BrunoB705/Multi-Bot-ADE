"use client";

import { createContext, useContext } from "react";
import {
  AgentProfile,
  Conversation,
  ProviderItem,
  ProviderModelItem,
  RoutineItem,
  SandboxFileItem,
  WorkflowNodeRunItem,
} from "@/lib/api";

export type WorkflowNodeKind =
  | "trigger"
  | "agent"
  | "condition"
  | "approval"
  | "output"
  | "note";

export type TriggerKind = "schedule" | "manual" | "input" | "webhook";
export type ScheduleMode = "daily" | "weekly" | "interval" | "cron";
export type ConditionOperator =
  | "contains"
  | "not_contains"
  | "equals"
  | "not_empty"
  | "regex"
  | "number_lt"
  | "number_gt";
export type OutputKind = "notification" | "chat" | "file" | "board_note" | "webhook";
export type StickyNoteColor = "amber" | "sky" | "emerald" | "rose" | "violet";

export interface TriggerNodeData extends Record<string, unknown> {
  label?: string;
  triggerKind?: TriggerKind;
  scheduleMode?: ScheduleMode;
  intervalDays?: number;
  intervalMinutes?: number;
  timeOfDay?: string;
  daysOfWeek?: number[];
  cronExpression?: string;
  timezone?: string;
  inputText?: string;
  payloadText?: string;
}

export interface AgentNodeData extends Record<string, unknown> {
  label?: string;
  agentId?: string;
  modelOverride?: string;
  providerConnectionId?: string;
  fastMode?: boolean;
  prompt?: string;
  instructionFilePath?: string;
  maxRetries?: number;
  retryDelaySeconds?: number;
  timeoutSeconds?: number;
  continueOnError?: boolean;
}

export interface ConditionNodeData extends Record<string, unknown> {
  label?: string;
  operator?: ConditionOperator;
  value?: string;
  caseSensitive?: boolean;
}

export interface ApprovalNodeData extends Record<string, unknown> {
  label?: string;
  title?: string;
  instructions?: string;
}

export interface OutputNodeData extends Record<string, unknown> {
  label?: string;
  outputKind?: OutputKind;
  title?: string;
  template?: string;
  conversationId?: string;
  filePath?: string;
  boardKind?: "finding" | "decision" | "blocker" | "progress";
  webhookUrl?: string;
  webhookCredentialId?: string;
  maxRetries?: number;
  retryDelaySeconds?: number;
  timeoutSeconds?: number;
  continueOnError?: boolean;
}

export interface StickyNoteNodeData extends Record<string, unknown> {
  text?: string;
  color?: StickyNoteColor;
}

export interface WorkflowCanvasContextValue {
  agents: AgentProfile[];
  conversations: Conversation[];
  providers: ProviderItem[];
  routines: RoutineItem[];
  instructionFiles: SandboxFileItem[];
  loadingInstructionFiles: boolean;
  modelsByProvider: Record<string, ProviderModelItem[]>;
  nodeRunsById: Record<string, WorkflowNodeRunItem>;
  activeWorkflowId: string | null;
  activeWorkflowWebhookEnabled: boolean;
  activeWorkflowHasWebhookToken: boolean;
  activeWorkflowRunId: string | null;
  runningNodeId: string | null;
  inspectedNodeId: string | null;
  isExecutingRun: boolean;
  updateNodeData: (nodeId: string, patch: Record<string, unknown>) => void;
  deleteNode: (nodeId: string) => void;
  runFromTrigger: (nodeId: string) => void;
  runSingleNode: (nodeId: string) => void;
  decideApprovalNode: (nodeId: string, approved: boolean) => void;
  onRotateWebhookToken: () => Promise<{ webhook_url: string; token: string } | null>;
  onDisableWebhook: () => Promise<void>;
  onInspectNode: (nodeId: string) => void;
  fetchProviderModels: (providerId: string) => void;
  refreshInstructionFiles: () => void;
  getUpstreamNodes: (nodeId: string) => Array<{ id: string; label: string; type: string }>;
}

const noop = () => {};

export const WorkflowCanvasContext = createContext<WorkflowCanvasContextValue>({
  agents: [],
  conversations: [],
  providers: [],
  routines: [],
  instructionFiles: [],
  loadingInstructionFiles: false,
  modelsByProvider: {},
  nodeRunsById: {},
  activeWorkflowId: null,
  activeWorkflowWebhookEnabled: false,
  activeWorkflowHasWebhookToken: false,
  activeWorkflowRunId: null,
  runningNodeId: null,
  inspectedNodeId: null,
  isExecutingRun: false,
  updateNodeData: noop,
  deleteNode: noop,
  runFromTrigger: noop,
  runSingleNode: noop,
  decideApprovalNode: noop,
  onRotateWebhookToken: async () => null,
  onDisableWebhook: async () => {},
  onInspectNode: noop,
  fetchProviderModels: noop,
  refreshInstructionFiles: noop,
  getUpstreamNodes: () => [],
});

export function useWorkflowCanvas(): WorkflowCanvasContextValue {
  return useContext(WorkflowCanvasContext);
}
