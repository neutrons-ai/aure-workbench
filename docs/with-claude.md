# Fitting with Claude and the NR Workbench

This guide is for you if you fit reflectometry data by talking to Claude, and
want every fit kept, compared, and the right one marked as the answer. You ask Claude, and Claude runs
`nrw` for you.

What `nrw` adds to your work with Claude:

- **Nothing is lost.** Every fit is kept with the exact model, data and
  settings that made it.
- **You decide which fit is the answer**, and why, and that is recorded.
- **Claude knows reflectometry.** Each project comes with short guides
  (*skills*) that Claude reads before it works.

## 1. Install nrw (once)

On a Mac, open the **Terminal** app (Applications → Utilities), paste this
line and press Enter:

```bash
curl -fsSL https://raw.githubusercontent.com/neutrons-ai/aure-workbench/main/install.sh | sh
```

On Windows, open **PowerShell**, paste this line and press Enter:

```powershell
irm https://raw.githubusercontent.com/neutrons-ai/aure-workbench/main/install.ps1 | iex
```

If the Mac asks to install developer tools, click **Install** and run the line
again once they are in. Then quit and reopen the Claude app, so that it finds
`nrw`.

## 2. Make a project folder

Make an empty folder for your analysis, for example `Documents/my-films`.
Open it in Claude Code (in the Claude app, start a Code session in that
folder), and ask:

> Set this folder up as an nrw project: run `nrw init`, then `nrw doctor`, and
> tell me if anything needs fixing.

## 3. Add a sample and its data

> Make a sample called Film1.

Copy your reduced data files into the folder `samples/Film1/data/steady/`
(drag them there in Finder or Explorer). Then tell Claude what the sample is:

> Film1 is a polystyrene film, about 50 nm, spun on silicon, measured in air.

## 4. Fit

> Make a model for Film1 and fit it.

For a more complex model, describe each layer and what may vary; Claude writes
the refl1d script for you. Change the model by asking again, and fit again:
each fit is kept. When the model is right, ask for the final numbers with
their uncertainties:

> Now fit it with DREAM.

Every fit lands in its own folder under `samples/Film1/results/`. Leave those
folders as they are: they are the record.

## 5. Compare your fits, and mark the good ones

Ask Claude about your fits as you would a colleague:

> Compare my last two fits of Film1: which is better, and why?

> Write a report on Film1.

Claude compares fits by their χ², their parameters and what changed between
them, and writes a sample's report in `samples/Film1/reports/`, with the
fits it rests on.

To curate your fits, look at them in your browser:

> Show me my fits in the browser.

Claude starts `nrw serve`; the page is at <http://127.0.0.1:8765>. The
**Fits** page shows every fit with its curves, its parameters and its χ². On
a fit's page you can:

- **Star** a fit worth coming back to;
- **Finalize** the one that is the answer, saying why;
- write **notes** about it.

You can ask Claude for these too: *"Star fit …"*, or *"Make fit … the final
one, because …"*.

## 6. Keep what you learned as a skill

A skill is a short guide that Claude reads before it works, kept in the
project's `skills/` folder. When you learn something worth keeping (how to
model your system, a mistake to avoid), ask:

> Turn what we learned about modelling PS films into a new skill.

From then on, Claude uses it in this project.

**Bring in what you learned elsewhere.** If you already worked out how to fit
your system in another folder or project, with Claude or on your own, tell
Claude where it is:

> Let's transfer the knowledge we got in ~/Documents/old-fits into skills here.

Claude reads that folder (allow it when it asks), and writes what it finds
worth keeping as skills in this project.

**To share it with everyone who uses nrw**, open a new issue at
<https://github.com/neutrons-ai/aure-workbench/issues/new>, say what the
skill is for, and attach or paste its `SKILL.md`. We add it to the skills
that come with nrw.

## Keeping nrw up to date

Run the install line from step 1 again. Then, in your project, ask Claude to
update the project: that brings its skills up to date, and never changes a
file you have edited.

If something does not work, ask Claude what is wrong: `nrw doctor` says, and
how to fix it.
