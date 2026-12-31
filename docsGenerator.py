import inspect
import json
import os
import sys
from glob import glob

from discord import app_commands
from discord.ext import commands

from project.data import CACHE, VERSION


class DocGenerator() :


	def __init__(self) :
		self.command_cache = {}
		self.start()
		self.create_cache_File()



	def start(self) :
		print("===Generating Documentation===")
		sys.path.append(os.path.dirname(os.path.abspath(__file__)))
		count = 1

		if os.path.exists('docs/commands/'):
			for f in os.listdir('docs/commands/'):
				os.remove(os.path.join('docs/commands/', f))

		for file in glob(os.path.join(os.path.dirname(os.path.abspath(__file__)), "modules", "*.py")) :

			if file.split("\\")[-1].lower() in ['logs.py', 'lobbyevents.py', 'queuetask.py', 'devtools.py', 'inviteinfo.py', 'tasks.py'] :
				continue

			self.load_file(file, nav=count)
			count += 1


	def load_file(self, file, nav=1) :
		name = os.path.splitext(os.path.basename(file))[0]
		document = f"docs/commands/{name}.md"
		if name == "__init__" :
			return
		# create the document
		for dirc in ["docs", "docs/commands"] :
			if not os.path.exists(dirc) :
				os.mkdir(dirc)




			# add package prefix to name
		module_name = f"modules.{name}"
		module = __import__(module_name, fromlist=[name])

		with open(document, "w", encoding="utf-8") as docfile :


			for member in dir(module) :
				# do something with the member named ``member``
				if member.startswith("_") :
					continue

				if member == name :
					tclass = getattr(module, member)
					if inspect.ismodule(tclass) :
						continue

					print(f"- Documenting Module: {name}")
					docfile.write(self.document_header(tclass, name, nav))

					for _, member_obj in inspect.getmembers(module, inspect.isclass) :
						# Check if the class is defined in the module we are inspecting
						if member_obj.__module__ == module_name :
							# Correctly check for inheritance using the class objects
							if issubclass(member_obj, (commands.Cog, commands.GroupCog)) :
								domain = name
								break

					for function in tclass.__dict__ :
						self.command_line(docfile, function, tclass, domain,)
	def document_header(self, module, module_name: str, nav) :

		# Use the cog's own docstring. inspect.getdoc walks the class hierarchy,
		# so a cog without its own docstring would otherwise leak the internal
		# discord.py Cog base-class docstring into the public docs. Guard against that.
		doc = inspect.getdoc(module)
		if doc is None or doc == inspect.getdoc(commands.Cog) :
			doc = module.__doc__ or "Commands for this module."

		return f"""---
layout: default
title: {module_name}
parent: Commands
nav_order: {nav}
---

<h1>{module_name}</h1>
<h6>version: {VERSION}</h6>
<h6>Documentation automatically generated from docstrings.</h6>

{doc}


"""

	def command_line(self, docfile, function, tclass, domain, cachefile=None) :
		if function.startswith("_") or function.startswith('cog') or function.startswith('cog') or function.startswith('before_') :
			return

		func_obj = getattr(tclass, function)
		# Only commands: a cog's helper methods (run_setup, setup_failed) are nothing a member can use.
		if not isinstance(func_obj, (app_commands.Command, commands.Command)) :
			return

		# Skip background event listeners (e.g. on_member_remove). They are not
		# commands users can run, so they should not appear in the command docs.
		if getattr(func_obj, '__cog_listener__', False) or function.startswith('on_') :
			return

		# Skip developer/owner-only commands (marked with @commands.is_owner() or DevTools' @check_access()).
		# These are internal tools and should not be exposed to server admins.
		checks = getattr(func_obj, 'checks', None) or []
		if any(getattr(c, '__qualname__', '').startswith(('is_owner', 'check_access')) for c in checks) :
			return
		docstring = ""
		# Check if it's a decorated command with a callback
		if hasattr(func_obj, 'callback') :
			docstring = inspect.getdoc(func_obj.callback)
		# Check if it's a callable function
		elif callable(func_obj) :
			docstring = inspect.getdoc(func_obj)

		if not docstring :
			docstring = "Missing Documentation"
		param_string = ""
		try :
			# Use the callback if it exists, otherwise use the function object itself
			target_func = func_obj.callback if hasattr(func_obj, 'callback') else func_obj
			sig = inspect.signature(target_func)
			# Filter out 'self' and 'interaction' from the parameters
			params = [p for p in sig.parameters if p not in ('self', 'interaction')]
			if params :
				# Format parameters like: <param1> <param2>
				param_string = " " + " ".join([f"<{p}>" for p in params])
		except (ValueError, TypeError) :
			print("Could not retrieve signature for function:", function)
			# This can happen for objects that are not inspectable
			pass
		# The slash command as members type it; the python name (verify_button, support_help) means nothing to them.
		usage = self.command_path(func_obj, function, tclass)
		self.add_command_to_cache(usage, docstring)



		# Use the slash command's name where it differs from the python function (e.g. support_help -> help).
		command_name = getattr(func_obj, 'name', function)
		docfile.write(f"### `{command_name}`\n\n"
		              f"**Usage:** `{usage}{param_string}`\n\n"
		              f"> {docstring}\n\n"
		              f"---\n\n")


	@staticmethod
	def command_path(func_obj, function, tclass) -> str :
		"""'/lobby button' for a slash command in a group cog, '/bug' for one in a plain cog."""
		name = getattr(func_obj, 'name', function)
		if not isinstance(func_obj, app_commands.Command) :
			# Prefix commands (e.g. ?approve) keep their bare name.
			return name
		group = getattr(tclass, '__cog_group_name__', None) if issubclass(tclass, commands.GroupCog) else None
		return f"/{group} {name}" if group else f"/{name}"

	def add_command_to_cache(self, usage, docstring) :
		# if domain not in self.command_cache :
		# 	self.command_cache[domain] = {}
		# self.command_cache[domain][function] = docstring
		self.command_cache[usage] = docstring

	def create_cache_File(self):
		print(f"===Creating command cache file===")
		with open(CACHE, "w", encoding="utf-8") as cachefile:
			json.dump(self.command_cache, cachefile, indent=4)
		print("===Command cache file created===")


DocGenerator()
