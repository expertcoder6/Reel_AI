import { Workspace } from "@/components/projects/workspace";

export default async function ProjectPage({ params }: { params: Promise<{ projectId: string }> }) {
  const { projectId } = await params;
  return <Workspace projectId={encodeURIComponent(projectId)} />;
}
