import {
  BadgeCheck,
  Check,
  ClipboardCheck,
  ClipboardList,
  CircleAlert,
  CircleCheck,
  CircleDashed,
  CircleHelp,
  CircleX,
  Clock,
  FileCode,
  LoaderCircle,
  OctagonPause,
  Handshake,
  MessagesSquare,
  Phone,
  Search,
  Send,
  SkipForward,
  TriangleAlert,
  Users,
  UserSearch,
  WandSparkles,
} from 'lucide-react';
import type { StatusIcon as StatusIconName } from '@/types';

const icons = {
  'badge-check': BadgeCheck,
  check: Check,
  'circle-alert': CircleAlert,
  'circle-check': CircleCheck,
  'circle-dashed': CircleDashed,
  'circle-help': CircleHelp,
  'circle-x': CircleX,
  'clipboard-check': ClipboardCheck,
  'clipboard-list': ClipboardList,
  clock: Clock,
  'file-code': FileCode,
  handshake: Handshake,
  'loader-circle': LoaderCircle,
  'messages-square': MessagesSquare,
  'octagon-pause': OctagonPause,
  phone: Phone,
  search: Search,
  send: Send,
  'skip-forward': SkipForward,
  'triangle-alert': TriangleAlert,
  'user-search': UserSearch,
  users: Users,
  'wand-sparkles': WandSparkles,
} satisfies Record<StatusIconName, typeof Check>;

export function StatusIcon({
  name,
  className,
}: {
  readonly name: StatusIconName;
  readonly className?: string;
}) {
  const Icon = icons[name];
  return <Icon aria-hidden="true" className={className} />;
}
