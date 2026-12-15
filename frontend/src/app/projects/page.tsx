import { ProjectList } from "@/components/projects/project-list";

export default function Projects() {
  return (<><h1 className="text-2xl font-bold">All projects</h1><ProjectList limit={100} /></>);
}
