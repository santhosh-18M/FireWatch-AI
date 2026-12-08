import type { ComponentPropsWithoutRef, ReactNode } from 'react';

interface GlassCardProps extends Omit<ComponentPropsWithoutRef<'div'>, 'children'> {
  children: ReactNode;
  hover?: boolean;
}

export default function GlassCard({ children, className = '', hover = false, ...props }: GlassCardProps) {
  return (
    <div
      {...props}
      className={`glass-card rounded-2xl ${hover ? 'glass-card-hover' : ''} ${className}`}
    >
      {children}
    </div>
  );
}
