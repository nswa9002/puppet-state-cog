from .puppetstate import PuppetState


async def setup(bot):
    await bot.add_cog(PuppetState(bot))
