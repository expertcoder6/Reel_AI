import Link from "next/link";
import { ProjectList } from "@/components/projects/project-list";

export default function Dashboard() {
  return (
    <>
      <section className="rounded-2xl bg-brand p-6 text-white sm:p-8">
        <h1 className="text-2xl font-bold sm:text-3xl">Turn an idea into a video</h1>
        <p className="mt-1 max-w-xl text-white/80">Write a prompt or paste a script, approve the storyboard, then download the MP4.</p>
        <Link href="/projects/new" className="mt-4 inline-block rounded-lg bg-white px-4 py-2 text-sm font-semibold text-brand">
          Create new video
        </Link>
      </section>
      <h2 className="text-lg font-semibold">Recent projects</h2>
      <ProjectList limit={9} />
    </>
  );
}
